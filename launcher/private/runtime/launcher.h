// The generated translation unit selects features and supplies payload().
// Layout: flags, typed NUL-terminated arguments, zero, name/value pairs, zero.
// A template is a sequence of typed literal and runfile pieces ending in zero.
// Only environment values may prefix the type with '<' (prepend) or '>' (append).
#pragma once
#include "base.h"

#ifdef _WIN32
static constexpr char pathSeparator = ';';
// GetEnvironmentStringsW supplies a sorted block. Preserve its order when
// inserting names, including the hidden drive entries that start with '='.
static int compareKey(Str entry, Str name) {
  auto fold = [](byte c) { return (c >= 'a' && c <= 'z') ? c - 32 : int(c); };
  while (*name && *entry != '=' && fold(*entry) == fold(*name)) {
    ++entry;
    ++name;
  }
  return (*entry == '=' ? 0 : fold(*entry)) - fold(*name);
}
static bool keyMatch(Str entry, Str name) {
  return compareKey(entry, name) == 0;
}
#else
static constexpr char pathSeparator = ':';
static bool keyMatch(Str entry, Str name) {
  return prefix(entry, name) && entry[len(name)] == '=';
}
#endif
static Str envValue(Str *env, Str name) {
  for (; *env; env++)
    if (keyMatch(*env, name))
      return *env + len(name) + 1;
  return nullptr;
}
#if HL_RUNFILES
#include "runfiles.h"
#else
struct Runfiles {};
#endif

static Str readText(Str &cursor) {
  Str s = cursor;
  cursor += len(cursor) + 1;
  return s;
}
static Str value(Arena &a, Runfiles &rf, Str &cur, Str *identity = nullptr) {
  char type = *cur++;
#if HL_TEMPLATES
  if (type == 't') {
    Buffer text;
    while (*cur) {
      bool transform = *cur++ == 'r';
      Str s = readText(cur);
      text.text(a, transform ? rf.resolve(a, s) : s);
    }
    ++cur;
    text.put(a, 0);
    return text.data;
  }
#endif
  Str s = readText(cur);
#if HL_LOOKUP
  if (type == 'r')
    return rf.resolve(a, s, identity);
#endif
  return s;
}
#if HL_ENV_EXTEND
static Str extendedValue(Arena &a, Runfiles &rf, Str &cur, Str inherited) {
  bool prepend = *cur++ == '<';
#if HL_LOOKUP
  // An empty runfile name would resolve to the runfiles directory.
  if (*cur == 'r' && !cur[1]) {
    cur += 2;
    return inherited ? inherited : "";
  }
#endif
  Str embedded = value(a, rf, cur);
  if (!inherited || !*inherited)
    return embedded;
  if (!*embedded)
    return inherited;
  Str first = prepend ? embedded : inherited;
  Str last = prepend ? inherited : embedded;
  // Copy the first terminator too, then replace it with the separator.
  usize n = len(first);
  char *joined = a.join(first, last, n + 1);
  joined[n] = pathSeparator;
  return joined;
}
#endif
struct Environment {
  Arena &a;
  Str *entries;
  usize count;
  void set(Str name, Str val) {
    usize kept = 0;
    for (usize i = 0; i < count; ++i)
      if (!keyMatch(entries[i], name))
        entries[kept++] = entries[i];
    count = kept;
    if (val) {
      usize at = count++;
#ifdef _WIN32
      while (at && compareKey(entries[at - 1], name) > 0) {
        entries[at] = entries[at - 1];
        --at;
      }
#endif
      entries[at] = a.cat(name, a.cat("=", val));
    }
    entries[count] = nullptr;
  }
};

#ifndef _WIN32
[[noreturn]] static void execOrFail(Str program, Str *args, Str *env) {
  if (execute(program, args, env) == E2BIG)
    fail("argument and environment size exceeds OS limit");
  fail("cannot execute ", program);
}
#endif

#ifdef HL_DIRECT_LINUX
extern "C" [[noreturn]] void start_linux(usize *stack) {
  const usize argc = stack[0];
  Str *env = reinterpret_cast<Str *>(stack + argc + 2);
  // All arguments are literals. Skip flags and the first type byte.
  Str program = payload() + 2;
#if HL_ARGC <= 2
  // Reuse the startup vector, including the former argc word for one
  // prepended argument. Empty startup vectors have no argv[0] to replace.
  Str empty[HL_ARGC + 1];
  empty[HL_ARGC] = nullptr;
  Str *args = argc ? reinterpret_cast<Str *>(stack + (2 - HL_ARGC)) : empty;
  args[0] = program;
#if HL_ARGC == 2
  args[1] = payload() + HL_ARG1_OFFSET;
#endif
#else
  // Allocate exactly enough pointers, including the final null.
  usize tail = argc ? argc : 1;
  if (tail > ~usize(0) / sizeof(Str) - HL_ARGC)
    fail("allocation overflow");
  Str *args = (Str *)allocate((tail + HL_ARGC) * sizeof(Str));
  if (!args)
    fail("out of memory");
  Str cur = payload() + 1;
  for (usize i = 0; i < HL_ARGC; ++i) {
    ++cur;
    args[i] = readText(cur);
  }
  // The caller's arguments, including their null sentinel, precede envp.
  memcpy(args + HL_ARGC, stack + (argc ? 2 : 1), tail * sizeof(Str));
#endif
  execOrFail(program, args, env);
}
#else
[[noreturn]] static void run(Process &p) {
  Arena &a = p.mem;
  Str config = payload();
  Str cur = config;
  unsigned flags = byte(*cur++);
  Runfiles rf;
#if HL_RUNFILES
  if (flags & 3)
    rf.discover(p);
#endif
  Str identity = nullptr;
#ifdef HL_ARGC
  usize capacity = HL_ARGC;
#else
  usize capacity = payloadCount(config - 32);
#endif
  usize tail = p.argc ? usize(p.argc) : 1;
  Str *args = a.get<Str>(add(capacity, tail));
  for (usize i = 0; i < capacity; ++i)
    args[i] = value(a, rf, cur, i ? nullptr : &identity);
  ++cur; // Skip the argument-list terminator.
  usize count = capacity;
  Str program = args[0];
  if (identity)
    args[0] = identity;
  for (int i = 1; i < p.argc; ++i)
    args[count++] = p.argv[i];
  args[count] = nullptr;
  Str *env = p.env;
#if HL_EXPORT || HL_ENV
  if ((flags & 2) || *cur) {
    usize n = 0;
    while (env[n])
      ++n;
    usize extra = 4;
#ifdef HL_ENVC
    extra += HL_ENVC;
#elif HL_ENV
    extra = add(extra, payloadCount(config - 24));
#endif
    Environment e = {a, a.get<Str>(add(n, extra)), n};
    memcpy(e.entries, env, (n + 1) * sizeof(Str));
#if HL_EXPORT
    if (flags & 2) {
      e.set("RUNFILES_DIR", rf.dir);
      e.set("JAVA_RUNFILES", rf.dir);
      e.set("RUNFILES_MANIFEST_FILE", rf.manifest);
#if HL_OWN_RUNFILES
      // The inherited value describes the caller's runfiles. Some libraries
      // would now look for a manifest that the child doesn't get.
      if (rf.dir)
        e.set("RUNFILES_MANIFEST_ONLY", nullptr);
#endif
    }
#endif
#if HL_ENV
    while (*cur) {
      Str key = readText(cur), val;
#if HL_ENV_EXTEND
      if (*cur == '<' || *cur == '>')
        val = extendedValue(a, rf, cur, envValue(p.env, key));
      else
#endif
        val = value(a, rf, cur);
      e.set(key, val);
    }
#endif
    env = e.entries;
  }
#endif
#if HL_SEARCH
  if (flags & 4) {
    Str path = envValue(env, "PATH");
    if (!path)
      fail("PATH is unset: ", program);
    for (;;) {
      Str end = endOf(path, pathSeparator);
#ifdef _WIN32
      Str file = a.join(path, a.cat("\\", program), end - path);
      if (path == end)
        file = a.cat(".\\", program);
      if (!exists(file, false)) {
        file = a.cat(file, ".exe");
        if (!exists(file, false))
          file = nullptr;
      }
      if (file) {
        program = file;
        break;
      }
#else
      Str file =
          path == end ? program : a.join(path, a.cat("/", program), end - path);
      int error = execute(file, args, env);
      if (error != ENOENT && error != EACCES && error != ENOTDIR)
        fail("cannot execute ", file);
#endif
      if (!*end)
        fail("not executable on PATH: ", program);
      path = end + 1;
    }
  }
#endif
#ifdef _WIN32
  launchWindows(p, program, args, env, config[1] == 'a' && !(flags & 4));
#else
  execOrFail(program, args, env);
#endif
}
#endif
