// SPDX-License-Identifier: GPL-2.0-only
// Exercise the actual shared library through the Kodi C ABI without a Kodi
// profile.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include <cassert>
#include <cstdio>
#include <cstring>
#include <dlfcn.h>
#include <kodi/c-api/addon-instance/inputstream.h>
#include <kodi/versions.h>
#include <pthread.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

// One startup buffer, with the last packet at a different sample rate.
constexpr unsigned int PACKETS = 20;

static DEMUX_PACKET *allocate(void *, int size) {
  // The test consumes each packet completely before asking for another.
  static DEMUX_PACKET packet;
  static uint8_t data[480 * 8];
  assert(size >= 0 && size <= sizeof(data));
  packet = {};
  packet.pData = data;
  return &packet;
}

static void *produce(void *arg) {
  int fd = accept(*static_cast<int *>(arg), nullptr, nullptr);
  assert(fd >= 0);
  for (unsigned i = 0; i < PACKETS; ++i) {
    uint32_t rate = i + 1 == PACKETS ? 48000 : 44100;
    struct {
      uint32_t rate, position, duration, track, live;
      float samples[480 * 2];
    } frame = {rate, 1000 + i * 10, 60000, 42, 0, {0.125f, -0.25f}};
    int size = 20 + rate / 100 * 8;
    assert(send(fd, &frame, size, 0) == size);
  }
  uint32_t seek[2];
  assert(recv(fd, seek, sizeof(seek), 0) == sizeof(seek));
  assert(seek[0] == 42 && seek[1] == 21000);
  close(fd);
  return nullptr;
}

int main(int argc, char **argv) {
  assert(argc == 2);
  alarm(10);
  void *lib = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
  if (!lib) {
    fprintf(stderr, "%s\n", dlerror());
    return 1;
  }
  auto version = reinterpret_cast<const char *(*)(int)>(
      dlsym(lib, "ADDON_GetTypeVersion"));
  auto create =
      reinterpret_cast<ADDON_STATUS (*)(void *)>(dlsym(lib, "ADDON_Create"));
  assert(create && version);
  assert(!strcmp(version(ADDON_INSTANCE_INPUTSTREAM),
                 ADDON_INSTANCE_VERSION_INPUTSTREAM));
  assert(!strcmp(version(ADDON_GLOBAL_MAIN), ADDON_GLOBAL_VERSION_MAIN));

  KodiToAddonFuncTable_Addon addon{};
  AddonGlobalInterface global{};
  global.toAddon = &addon;
  assert(create(&global) == ADDON_STATUS_OK);
  KodiToAddonFuncTable_InputStream api{};
  AddonToKodiFuncTable_InputStream callbacks{};
  callbacks.allocate_demux_packet = allocate;
  AddonInstance_InputStream stream{};
  stream.toAddon = &api;
  stream.toKodi = &callbacks;
  KODI_ADDON_INSTANCE_INFO info{};
  info.type = ADDON_INSTANCE_INPUTSTREAM;
  info.version = ADDON_INSTANCE_VERSION_INPUTSTREAM;
  KODI_ADDON_INSTANCE_FUNC functions{};
  KODI_ADDON_INSTANCE_STRUCT instance{};
  instance.info = &info;
  instance.functions = &functions;
  instance.inputstream = &stream;
  assert(addon.create_instance(global.addonBase, &instance) == ADDON_STATUS_OK);

  INPUTSTREAM_PROPERTY props{};
  props.m_strURL = "soloist://invalid/audio";
  assert(!api.open(&stream, &props));
  int listener = socket(AF_UNIX, SOCK_SEQPACKET, 0);
  sockaddr_un addr{};
  addr.sun_family = AF_UNIX;
  int len = snprintf(addr.sun_path + 1, sizeof(addr.sun_path) - 1,
                     "soloist.lite.%032x", getpid());
  assert(bind(listener, reinterpret_cast<sockaddr *>(&addr),
              offsetof(sockaddr_un, sun_path) + 1 + len) == 0);
  assert(listen(listener, 1) == 0);
  pthread_t thread;
  assert(pthread_create(&thread, nullptr, produce, &listener) == 0);
  char url[64];
  snprintf(url, sizeof(url), "soloist://%032x/audio", getpid());
  props.m_strURL = url;
  assert(api.open(&stream, &props));
  for (unsigned i = 0; i < PACKETS; ++i) {
    const bool switched = i + 1 == PACKETS;
    if (switched) {
      auto change = api.demux_read(&stream);
      assert(change && change->iStreamId == DEMUX_SPECIALID_STREAMCHANGE);
    }
    INPUTSTREAM_IDS ids{};
    assert(api.get_stream_ids(&stream, &ids) && ids.m_streamCount == 1);
    int id = ids.m_streamIds[0];
    assert(id == (switched ? 2 : 1));
    INPUTSTREAM_INFO format{};
    assert(api.get_stream(&stream, id, &format, nullptr, nullptr));
    assert(format.m_SampleRate == (switched ? 48000 : 44100));
    assert(format.m_Channels == 2 && format.m_BitsPerSample == 32);
    assert(!strcmp(format.m_codecName, "pcm_f32le"));
    auto packet = api.demux_read(&stream);
    assert(packet && packet->iStreamId == id && packet->pts == i * 10000);
    assert(packet->iSize == format.m_SampleRate / 100 * 8);
    const float expected[] = {0.125f, -0.25f};
    assert(!memcmp(packet->pData, expected, sizeof(expected)));
  }
  // A pause must let Kodi process commands without signalling end of stream.
  auto empty = api.demux_read(&stream);
  assert(empty && empty->iSize == 0);
  assert(api.get_total_time(&stream) == 60000 && api.get_time(&stream) == 1190);
  assert(api.pos_time(&stream, 21000));
  assert(pthread_join(thread, nullptr) == 0);
  close(listener);
  api.demux_abort(&stream);
  api.close(&stream);
  addon.destroy_instance(global.addonBase, &instance);
  addon.destroy(global.addonBase);
  dlclose(lib);
  puts("InputStream OK");
}
