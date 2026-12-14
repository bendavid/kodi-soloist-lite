// SPDX-License-Identifier: GPL-2.0-only
// InputStream for service.soloist.lite. See pcm.py for the producer.
#include <kodi/addon-instance/Inputstream.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <deque>
#include <memory>
#include <mutex>
#include <poll.h>
#include <string>
#include <sys/socket.h>
#include <sys/un.h>
#include <thread>
#include <unistd.h>
#include <utility>

namespace {
using namespace kodi::addon;
constexpr size_t LEAD = 20;         // 200 ms, once per playback
constexpr size_t MAX_PACKETS = 200; // bounded even when Kodi stops reading
constexpr int FRAME_BYTES = 2 * sizeof(float);
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__ && FRAME_BYTES == 8);

// One Linux SOCK_SEQPACKET record per 10 ms. The final field is variable
// length.
struct Packet {
  uint32_t rate, position, duration, track, live;
  float audio[1920 * 2];
  int bytes() const { return (rate / 100) * FRAME_BYTES; }
};
static_assert(offsetof(Packet, audio) == 20);

class Soloist final : public CInstanceInputStream {
public:
  explicit Soloist(const IInstanceInfo &info) : CInstanceInputStream(info) {}
  ~Soloist() override { Close(); }

  void GetCapabilities(InputstreamCapabilities &caps) override {
    caps.SetMask(INPUTSTREAM_SUPPORTS_IDEMUX | INPUTSTREAM_SUPPORTS_PAUSE |
                 INPUTSTREAM_SUPPORTS_SEEK | INPUTSTREAM_SUPPORTS_IPOSTIME |
                 INPUTSTREAM_SUPPORTS_IDISPLAYTIME);
  }

  bool Open(const InputstreamProperty &props) override {
    // The URL is a random session ID. Never open an arbitrary path or host.
    const std::string url = props.GetURL();
    const std::string prefix = "soloist://";
    if (url.size() != prefix.size() + 32 + 6 ||
        url.compare(0, prefix.size(), prefix) ||
        url.compare(url.size() - 6, 6, "/audio"))
      return false;
    const auto token = url.substr(prefix.size(), 32);
    if (token.find_first_not_of("0123456789abcdef") != std::string::npos)
      return false;

    const std::string name = "soloist.lite." + token;
    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    // Abstract namespace. No socket file to follow, replace or clean up.
    std::memcpy(addr.sun_path + 1, name.data(), name.size());
    m_fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (m_fd < 0 ||
        connect(m_fd, reinterpret_cast<sockaddr *>(&addr),
                offsetof(sockaddr_un, sun_path) + 1 + name.size()) != 0)
      return false;
    ucred peer{};
    socklen_t length = sizeof(peer);
    if (getsockopt(m_fd, SOL_SOCKET, SO_PEERCRED, &peer, &length) != 0 ||
        peer.pid != getpid() || peer.uid != geteuid())
      return false;

    m_reader = std::thread(&Soloist::ReadPackets, this);
    std::unique_lock<std::mutex> lock(m_mutex);
    if (!WaitForPackets(lock, 2000, LEAD))
      return false;
    m_rate = m_queue.front()->rate;
    m_duration = m_queue.front()->duration;
    return true;
  }

  bool IsRealTimeStream() override { return m_live; }
  void DemuxAbort() override {
    m_done = true;
    m_ready.notify_all();
  }

  void Close() override {
    DemuxAbort();
    if (m_reader.joinable())
      m_reader.join();
    if (m_fd >= 0) {
      close(m_fd);
      m_fd = -1;
    }
  }

  int GetTime() override { return m_position; }
  int GetTotalTime() override { return m_duration; }

  // Only Kodi-initiated seeks enter this callback. Spotify's position updates
  // travel in-band with PCM and never trigger a second user command.
  bool PosTime(int ms) override {
    const int duration = m_duration;
    if (m_done || duration <= 0)
      return false;
    const uint32_t request[] = {
        m_track.load(), static_cast<uint32_t>(std::clamp(ms, 0, duration - 1))};
    if (send(m_fd, request, sizeof(request), MSG_NOSIGNAL) != sizeof(request))
      return false;
    m_pts = static_cast<int64_t>(request[1]) * 1000;
    m_position = request[1];
    return true;
  }

  void DemuxFlush() override {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_queue.clear();
  }

  bool GetStreamIds(std::vector<unsigned int> &ids) override {
    ids.push_back(m_id);
    return true;
  }
  bool GetStream(int id, InputstreamInfo &info) override {
    if (id != m_id)
      return false;
    info.SetStreamType(INPUTSTREAM_TYPE_AUDIO);
    info.SetPhysicalIndex(m_id);
    info.SetCodecName("pcm_f32le");
    info.SetCodecInternalName("pcm_f32le");
    info.SetChannels(2);
    info.SetSampleRate(m_rate);
    info.SetBitRate(m_rate * 64);
    info.SetBitsPerSample(32);
    info.SetBlockAlign(FRAME_BYTES);
    return true;
  }
  bool OpenStream(int id) override { return id == m_id; }

  DEMUX_PACKET *DemuxRead() override {
    std::unique_lock<std::mutex> lock(m_mutex);
    // A short bounded wait lets Kodi process control messages during a pause.
    if (!WaitForPackets(lock, 15, 1)) {
      lock.unlock();
      return m_done ? nullptr : AllocateDemuxPacket(0);
    }
    if (m_rate != m_queue.front()->rate) {
      // Leave the first packet queued until Kodi has queried the new format.
      m_rate = m_queue.front()->rate;
      ++m_id;
      lock.unlock();
      auto change = AllocateDemuxPacket(0);
      if (change)
        change->iStreamId = DEMUX_SPECIALID_STREAMCHANGE;
      return change;
    }
    auto packet = std::move(m_queue.front());
    m_queue.pop_front();
    lock.unlock();
    const int bytes = packet->bytes();
    auto p = AllocateDemuxPacket(bytes);
    if (!p)
      return nullptr;
    p->iStreamId = m_id;
    p->iSize = bytes;
    std::memcpy(p->pData, packet->audio, bytes);
    // Keep media timestamps continuous across tracks and external seeks.
    // Kodi obtains track-relative time separately via IDisplayTime.
    p->pts = p->dts = m_pts;
    p->duration = 1000000.0 * (m_rate / 100) / m_rate;
    m_pts += p->duration;
    m_duration = packet->duration;
    m_position = packet->position;
    m_track = packet->track;
    return p;
  }

private:
  // Kodi can stop calling DemuxRead for a second during a seek. Keep draining
  // the kernel socket during that interval without blocking the sound server.
  void ReadPackets() {
    while (!m_done) {
      pollfd event{m_fd, POLLIN, 0};
      const int result = poll(&event, 1, 40);
      if (result == 0 || (result < 0 && errno == EINTR))
        continue;
      if (result < 0)
        break;
      // Receive directly into queue storage. Avoid copying or zeroing a
      // maximum-size (192 kHz) buffer for every 10 ms of 44.1 kHz audio.
      std::unique_ptr<Packet> in(new Packet);
      const auto n = recv(m_fd, in.get(), sizeof(Packet), MSG_TRUNC);
      if (n < 0 && (errno == EAGAIN || errno == EINTR))
        continue;
      if (n < 20 || in->rate < 8000 || in->rate > 192000 ||
          n != 20 + in->bytes() || in->duration > INT32_MAX ||
          in->position > INT32_MAX)
        break;
      if (in->live)
        m_live = true;
      {
        std::lock_guard<std::mutex> lock(m_mutex);
        if (m_queue.size() == MAX_PACKETS) {
          m_queue.pop_front();
          m_live = true;
        }
        m_queue.push_back(std::move(in));
      }
      m_ready.notify_one();
    }
    DemuxAbort();
  }

  bool WaitForPackets(std::unique_lock<std::mutex> &lock, int timeout,
                      size_t count) {
    return m_ready.wait_for(lock, std::chrono::milliseconds(timeout), [&] {
      return m_done || m_queue.size() >= count;
    }) && !m_done;
  }

  int m_fd{-1};
  std::atomic<bool> m_done{false}, m_live{false};
  std::thread m_reader;
  std::mutex m_mutex;
  std::condition_variable m_ready;
  std::deque<std::unique_ptr<Packet>> m_queue;
  uint32_t m_rate{0};
  int m_id{1};
  double m_pts{0};
  std::atomic<int> m_position{0}, m_duration{0};
  std::atomic<uint32_t> m_track{0};
};

class Addon final : public CAddonBase {
public:
  ADDON_STATUS CreateInstance(const IInstanceInfo &info,
                              KODI_ADDON_INSTANCE_HDL &handle) override {
    if (!info.IsType(ADDON_INSTANCE_INPUTSTREAM))
      return ADDON_STATUS_UNKNOWN;
    handle = new Soloist(info);
    return ADDON_STATUS_OK;
  }
};
} // namespace
ADDONCREATOR(Addon)
