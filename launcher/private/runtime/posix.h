// Hosted source builds use the target toolchain's startup code and libc.
#pragma once
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#if defined(_POSIX_MAPPED_FILES) && _POSIX_MAPPED_FILES >= 0
#include <sys/mman.h>
#endif

extern "C" char **environ;
using Handle = int;
static void *allocate(usize n) { return malloc(n); }
[[noreturn]] static void finish(int status) { _Exit(status); }
static Handle openFile(Str path, bool out) {
  return open(path, out ? O_WRONLY | O_CREAT : O_RDONLY, 0755);
}
static void closeFile(Handle fd) { close(fd); }
static long transfer(Handle fd, void *p, usize n, bool out) {
  ssize_t r;
  do {
    r = out ? write(fd, p, n) : read(fd, p, n);
  } while (r < 0 && errno == EINTR);
  return long(r);
}
static Str mapManifest(Handle fd, usize &size) {
  off_t n = lseek(fd, 0, SEEK_END);
  if (n <= 0 || off_t(usize(n)) != n)
    return nullptr;
  size = usize(n);
#if defined(_POSIX_MAPPED_FILES) && _POSIX_MAPPED_FILES >= 0
  void *p = mmap(nullptr, size, PROT_READ, MAP_PRIVATE, fd, 0);
  return p == MAP_FAILED ? nullptr : (Str)p;
#else
  // Some libcs, including WASI libc, have file I/O but no mappings.
  if (lseek(fd, 0, SEEK_SET) < 0)
    return nullptr;
  char *p = (char *)allocate(size);
  if (!p)
    fail("out of memory");
  for (usize offset = 0; offset < size;) {
    usize left = size - offset;
    long got = transfer(fd, p + offset, left > 65536 ? 65536 : left, false);
    if (got <= 0) {
      free(p);
      return nullptr;
    }
    offset += got;
  }
  return p;
#endif
}
static bool exists(Str path) { return access(path, F_OK) == 0; }
static bool cwd(char *buf, usize n) {
  if (getcwd(buf, n))
    return true;
  if (errno == ERANGE)
    return false;
  fail("cannot get working directory");
}

#if defined(__wasi__) && !defined(__wasix__)
// WASI Preview 1 has no process replacement API. The host must supply this
// import. As with execve, a successful call does not return.
extern "C" __attribute__((import_module("hermetic_launcher"),
                          import_name("execve"))) int
execute(Str, Str *, Str *);
#else
static int execute(Str file, Str *args, Str *env) {
  execve(file, const_cast<char *const *>(args), const_cast<char *const *>(env));
  return errno;
}
#endif
