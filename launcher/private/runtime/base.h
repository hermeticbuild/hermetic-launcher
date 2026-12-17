// Shared by single-translation-unit launchers and the host finalizer.
// Every allocation lives until exec or process exit.
#pragma once
using usize = decltype(sizeof(0));
using byte = unsigned char;
using uint = unsigned int;
using Str = const char *;
[[noreturn]] static void fail(Str msg, Str detail = "");

#if !defined(_WIN32) && !defined(__linux__) && !defined(__APPLE__)
#define HL_POSIX 1
#endif

#ifdef HL_POSIX
#include "posix.h"
#else
#if defined(_MSC_VER) && !defined(__clang__)
#pragma function(memcpy, memset)
#endif
extern "C" void *memcpy(void *dest, const void *src, usize count) {
  auto d = (volatile byte *)dest;
  auto s = (const byte *)src;
  while (count--)
    *d++ = *s++;
  return dest;
}
extern "C" void *memset(void *dest, int value, usize count) {
  auto d = (volatile byte *)dest;
  while (count--)
    *d++ = byte(value);
  return dest;
}
#ifdef __arm__
extern "C" void __aeabi_memcpy(void *d, const void *s, usize n) {
  memcpy(d, s, n);
}
extern "C" void __aeabi_memcpy4(void *d, const void *s, usize n) {
  memcpy(d, s, n);
}
extern "C" void __aeabi_memclr(void *d, usize n) { memset(d, 0, n); }
extern "C" void __aeabi_memclr4(void *d, usize n) { memset(d, 0, n); }
#endif
#ifdef __APPLE__
extern "C" void bzero(void *p, usize n) { memset(p, 0, n); }
#endif

#ifndef _WIN32
// Linux and Darwin share these errno values. Hosted targets use <errno.h>.
enum { ENOENT = 2, E2BIG = 7, EACCES = 13, ENOTDIR = 20 };
#endif
#ifdef __linux__
#include "linux.h"
#elif defined(__APPLE__)
#include "darwin.h"
#elif defined(_WIN32)
#include "win32.h"
#endif
#endif // HL_POSIX

static usize len(Str p) {
  Str q = p;
  while (*q)
    ++q;
  return q - p;
}
static bool prefix(Str s, Str pat) {
  while (*pat)
    if (*s++ != *pat++)
      return false;
  return true;
}
static bool equal(Str a, Str b) {
  while (*a && *a == *b) {
    ++a;
    ++b;
  }
  return *a == *b;
}
static bool suffix(Str a, Str b) {
  usize n = len(a), m = len(b);
  return n >= m && equal(a + n - m, b);
}
static Str endOf(Str s, char c) {
  while (*s && *s != c)
    ++s;
  return s;
}
static void emit(Handle h, const void *data, usize n) {
  auto p = (byte *)data;
  while (n) {
    long k = transfer(h, p, n > 0x40000000 ? 0x40000000 : n, true);
    if (k <= 0)
      finish(1);
    n -= k;
    p += k;
  }
}
static void message(Str s) {
  // The finalizer can stream a binary to stdout. The launcher has always
  // reported its own failures on stdout, including a lost runfiles argv[0].
#ifdef HL_FINALIZER
  emit(2, s, len(s));
#else
  emit(1, s, len(s));
#endif
}
[[noreturn]] static void fail(Str msg, Str detail) {
  message("ERROR: ");
  message(msg);
  message(detail);
  message("\n");
  finish(1);
}
static usize add(usize a, usize b) {
  if (a > ~usize(0) - b)
    fail("size overflow");
  return a + b;
}
struct Arena {
  byte *next = nullptr;
  usize left = 0;
  template <class T = char> T *get(usize count) {
    if (count > ~usize(0) / sizeof(T))
      fail("allocation overflow");
    return static_cast<T *>(bytes(count * sizeof(T)));
  }
  // Share the allocation code across character and pointer buffers.
  void *bytes(usize size) {
    usize n = add(size, 7) & ~usize(7);
    if (n > left) {
      left = n > 16384 ? n : 16384;
      next = (byte *)allocate(left);
      if (!next)
        fail("out of memory");
    }
    byte *p = next;
    next += n;
    left -= n;
    return p;
  }
  char *join(Str a, Str b, usize n) {
    usize m = len(b);
    auto p = get(add(n, add(m, 1)));
    memcpy(p, a, n);
    memcpy(p + n, b, m + 1);
    return p;
  }
  char *cat(Str a, Str b) { return join(a, b, len(a)); }
  char *copy(Str p, usize n) { return join(p, "", n); }
};
struct Buffer {
  char *data = nullptr;
  usize size = 0, capacity = 0;
  void reserve(Arena &a, usize need) {
    if (need <= capacity)
      return;
    capacity = need < 256 ? 256 : need;
    if (capacity <= ~usize(0) / 2)
      capacity *= 2;
    char *q = a.get(capacity);
    if (size)
      memcpy(q, data, size);
    data = q;
  }
  void push(Arena &a, const void *p, usize n) {
    reserve(a, add(size, n));
    memcpy(data + size, p, n);
    size += n;
  }
  void put(Arena &a, char c) { push(a, &c, 1); }
  void text(Arena &a, Str p) { push(a, p, len(p)); }
};
struct Process {
  Arena mem;
  int argc;
  Str *argv;
  Str *env;
  Str exe;
#ifdef _WIN32
  const wchar_t *tail;
#endif
};
// Literal Linux wrappers can consume the initial stack without a Process.
#if defined(__linux__) && !defined(HL_POSIX) && defined(HL_ARGC) &&            \
    !HL_RUNFILES && !HL_ENV && !HL_SEARCH && !HL_TEMPLATES
#define HL_DIRECT_LINUX 1
#else
[[noreturn]] static void run(Process &);
#ifdef HL_POSIX
int main(int argc, char **argv) {
  Process p = {
      {}, argc, const_cast<Str *>(argv), const_cast<Str *>(environ), nullptr};
  run(p);
}
#elif defined(__linux__)
extern "C" [[noreturn]] void start_linux(usize *stack) {
  Str *args = (Str *)(stack + 1);
  Process p = {{}, int(*stack), args, args + *stack + 1, nullptr};
#if HL_RUNFILES
  Str *end = p.env;
  while (*end)
    ++end;
  auto aux = (usize *)(end + 1);
  for (; aux[0]; aux += 2)
    if (aux[0] == 31)
      p.exe = (Str)aux[1];
#endif
  run(p);
}
#elif defined(__APPLE__)
extern "C" int darwin_main(int, const char **, const char **,
                           const char **) asm("_main");
int darwin_main(int argc, const char **argv, const char **env,
                const char **apple) {
  Str path = apple[0];
  if (path && prefix(path, "executable_path="))
    path += 16;
  Process p = {{}, argc, argv, env, path};
  run(p);
}
#else
#include "windows.h"
#endif
#endif
