// Keep the input handles open until we have compared them with the output.
// In particular, a symlink or a second hard link can name the template.
#pragma once

static Handle readInput(Arena &a, Buffer &buf, Str path) {
  Handle h = openFile(path, false);
  if (h < 0)
    fail("cannot open input: ", path);
  for (;;) {
    buf.reserve(a, add(buf.size, 4096));
    long n = transfer(h, buf.data + buf.size, 4096, false);
    if (n < 0)
      fail("cannot read input: ", path);
    if (!n)
      return h;
    buf.size += n;
  }
}

struct FileId {
  unsigned long long device, inode;
  bool operator==(FileId other) const {
    return device == other.device && inode == other.inode;
  }
};

#ifdef _WIN32
static FileId identity(Handle fd) {
  // BY_HANDLE_FILE_INFORMATION contains the volume serial and file index.
  Dword info[13];
  if (!GetFileInformationByHandle(fd, info))
    fail("cannot identify file");
  return {info[7],
          (static_cast<unsigned long long>(info[11]) << 32) | info[12]};
}
static bool prepare(Handle fd) { return SetEndOfFile(fd) != 0; }
#elif defined(HL_POSIX)
#include <sys/stat.h>
static FileId identity(Handle fd) {
  struct stat info;
  if (fstat(fd, &info))
    fail("cannot identify file");
  return {static_cast<unsigned long long>(info.st_dev),
          static_cast<unsigned long long>(info.st_ino)};
}
static bool prepare(Handle fd) {
  return !ftruncate(fd, 0) && !fchmod(fd, 0755);
}
#elif defined(__APPLE__)
static FileId identity(Handle fd) {
  // Darwin stat64 starts with dev_t (32 bits), mode, nlink and ino64_t.
  unsigned long long info[32];
  if (trap(339, fd, long(info)))
    fail("cannot identify file");
  return {info[0] & 0xffffffff, info[1]};
}
static bool prepare(Handle fd) {
  return !trap(201, fd, 0) && !trap(124, fd, 0755); // ftruncate, fchmod
}
#else
#if defined(__x86_64__)
enum { Fstat = 5, Ftruncate = 77, Fchmod = 91 };
#elif defined(__aarch64__) || defined(__riscv)
enum { Fstat = 80, Ftruncate = 46, Fchmod = 52 };
#elif defined(__arm__)
enum { Fstat = 197, Ftruncate = 93, Fchmod = 94 }; // fstat64
#elif defined(__s390x__)
enum { Fstat = 108, Ftruncate = 93, Fchmod = 94 };
#endif
static FileId identity(Handle fd) {
  unsigned long long info[32];
  if (call(Fstat, fd, long(info)))
    fail("cannot identify file");
#ifdef __arm__
  // ARM EABI stat64 puts the full inode at byte 96, after the timestamps.
  return {info[0], info[12]};
#else
  return {info[0], info[1]};
#endif
}
static bool prepare(Handle fd) {
  return !call(Ftruncate, fd, 0) && !call(Fchmod, fd, 0755);
}
#endif

static Handle openOutput(Str path, Handle input, Handle config) {
  // openFile creates missing files and leaves existing contents intact.
  Handle fd = openFile(path, true);
  if (fd < 0)
    fail("cannot create output: ", path);
  FileId id = identity(fd);
  if (id == identity(input) || (config >= 0 && id == identity(config)))
    fail("output would overwrite an input: ", path);
  if (!prepare(fd))
    fail("cannot prepare output: ", path);
  return fd;
}
