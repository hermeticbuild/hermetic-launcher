#pragma once
static wchar_t *wide(Arena &a, Str s) {
  int n = MultiByteToWideChar(65001, 8, s, -1, nullptr, 0);
  if (!n)
    fail("invalid UTF-8");
  auto w = a.get<wchar_t>(n);
  MultiByteToWideChar(65001, 8, s, -1, w, n);
  return w;
}
static Str utf8(Arena &a, Wide s) {
  int n = WideCharToMultiByte(65001, 0x80, s, -1, nullptr, 0, nullptr, nullptr);
  if (!n)
    fail("invalid UTF-16");
  char *t = a.get(n);
  WideCharToMultiByte(65001, 0x80, s, -1, t, n, nullptr, nullptr);
  return t;
}
// A verbatim Windows path bypasses MAX_PATH and also disables slash and
// dot normalization. Normalize first, then add the drive or UNC prefix.
static Wide filePath(Arena &a, Str p) {
  Wide path = wide(a, p);
  if (len(p) < 260 || prefix(p, "\\\\?\\") || prefix(p, "\\\\.\\"))
    return path;
  Dword n = GetFullPathNameW(path, 0, nullptr, nullptr);
  if (!n)
    return path;
  auto full = a.get<wchar_t>(usize(n) + 8) + 8;
  Dword used = GetFullPathNameW(path, n, full, nullptr);
  if (!used || used >= n)
    return path;
  // The drive prefix is the start of the UNC prefix.
  Wide verbatim = L"\\\\?\\UNC\\";
  if (full[0] == '\\' && full[1] == '\\') {
    memcpy(full - 6, verbatim, 8 * sizeof(wchar_t));
    return full - 6;
  }
  memcpy(full - 4, verbatim, 4 * sizeof(wchar_t));
  return full - 4;
}
static Handle openFile(Str p, bool out) {
  Arena a;
  return CreateFileW(filePath(a, p), out ? 0x40000000 : 0x80000000, 7, nullptr,
                     out ? 4 : 3, 0, 0);
}
static bool exists(Str p, bool allowDirectory) {
  Arena a;
  // Opening follows reparse points. A dangling link cannot supply argv[0].
  // FILE_FLAG_BACKUP_SEMANTICS allows opening directories.
  Handle h = CreateFileW(filePath(a, p), 0, 7, nullptr, 3,
                         allowDirectory ? 0x02000000 : 0, 0);
  if (h == -1)
    return false;
  CloseHandle(h);
  return true;
}
static Wide skipToken(Wide p) {
  while (*p == ' ' || *p == '\t')
    ++p;
  bool quoted = false;
  while (*p) {
    if (*p == '"')
      quoted = !quoted;
    if (!quoted && (*p == ' ' || *p == '\t'))
      break;
    ++p;
  }
  return p;
}
static void quote(Arena &a, Buffer &out, Str s) {
  // Leave simple tokens alone, including cmd.exe switches.
  Str scan = s;
  while (*scan && *scan != ' ' && *scan != '\t' && *scan != '"')
    ++scan;
  if (*s && !*scan) {
    out.text(a, s);
    return;
  }
  out.put(a, '"');
  while (*s) {
    Str start = s;
    while (*s == '\\')
      ++s;
    out.push(a, start, s - start);
    if (!*s || *s == '"')
      out.push(a, start, s - start);
    if (*s == '"')
      out.put(a, '\\');
    if (*s)
      out.put(a, *s++);
  }
  out.put(a, '"');
}
static Wide application(Arena &a, Str file, bool literal) {
  // Legacy raw names use Windows command-line lookup, including the
  // implicit .exe suffix. Resolved runfiles and PATH hits stay explicit.
  if (literal && !*endOf(file, '/') && !*endOf(file, '\\') &&
      !*endOf(file, ':'))
    return nullptr;
  Wide image = filePath(a, file);
  // Use the physical image for DLL lookup while keeping logical argv[0].
  Handle f = CreateFileW(image, 0, 7, nullptr, 3, 0, 0);
  if (f != -1) {
    Dword need = GetFinalPathNameByHandleW(f, nullptr, 0, 0);
    if (need) {
      auto real = a.get<wchar_t>(need);
      Dword result = GetFinalPathNameByHandleW(f, real, need, 0);
      if (result && result < need) {
        // DLLs with embedded manifests need the prefix from 247 characters.
        // Keep the usual spelling for short drive paths. Never strip UNC.
        bool shortDrive = result >= 6 && result <= 4 + 246 && real[0] == '\\' &&
                          real[1] == '\\' && real[2] == '?' &&
                          real[3] == '\\' && real[5] == ':';
        image = shortDrive ? real + 4 : real;
      }
    }
    CloseHandle(f);
  }
  return image;
}
[[noreturn]] static void launchWindows(Process &p, Str file, Str *args,
                                       Str *env, bool literal) {
  Arena &a = p.mem;
  Buffer head;
  for (usize i = 0; args[i]; i++) {
    if (i)
      head.put(a, ' ');
    quote(a, head, args[i]);
  }
  head.put(a, 0);
  Wide embedded = wide(a, head.data);
  usize n = 0, t = 0;
  while (embedded[n])
    ++n;
  while (p.tail[t])
    ++t;
  if (n + t >= 32767)
    fail("Windows command line exceeds 32767 UTF-16 units");
  auto cmd = a.get<wchar_t>(n + t + 1);
  memcpy(cmd, embedded, n * 2);
  memcpy(cmd + n, p.tail, (t + 1) * 2);
  Buffer block;
  if (env != p.env) {
    for (; *env; ++env) {
      Wide w = wide(a, *env);
      usize k = 0;
      while (w[k])
        ++k;
      block.push(a, w, (k + 1) * 2);
    }
    block.push(a, L"", 2);
  }
  Startup info = {};
  info.size = sizeof(info);
  info.flags = 0x100;
  info.input = GetStdHandle(-10);
  info.output = GetStdHandle(-11);
  info.error = GetStdHandle(-12);
  Child child;
  Wide image = application(a, file, literal);
  // Leave console events to the child. If this process exited first, closing
  // the job would kill the child during its cleanup. A null handler would not
  // do. The child would inherit it and ignore Ctrl-C.
  SetConsoleCtrlHandler([](Dword) { return 1; }, 1);
  if (!CreateProcessW(image, cmd, nullptr, nullptr, 1, 0x404, block.data,
                      nullptr, &info, &child))
    fail("CreateProcessW failed: ", file);
  Handle job = CreateJobObjectW(nullptr, nullptr);
  JobLimits limits = {};
  limits.flags = 0x2000;
  bool assigned = job &&
                  SetInformationJobObject(job, 9, &limits, sizeof(limits)) &&
                  AssignProcessToJobObject(job, child.process);
  if (ResumeThread(child.thread) == 0xffffffff) {
    TerminateProcess(child.process, 1);
    fail("ResumeThread failed");
  }
  CloseHandle(child.thread);
  Dword status;
  if (WaitForSingleObject(child.process, 0xffffffff) != 0 ||
      !GetExitCodeProcess(child.process, &status))
    fail("cannot wait for child");
  if (assigned) {
    limits.flags = 0;
    SetInformationJobObject(job, 9, &limits, sizeof(limits));
  }
  finish(status);
}
extern "C" void start_windows() {
  Process p = {};
  Arena &a = p.mem;
  Wide cmd = GetCommandLineW();
#ifdef HL_FINALIZER
  auto argv = CommandLineToArgvW(cmd, &p.argc);
  if (!argv)
    fail("invalid command line");
  p.argv = a.get<Str>(p.argc + 1);
  for (int i = 0; i < p.argc; i++)
    p.argv[i] = utf8(a, argv[i]);
  p.argv[p.argc] = nullptr;
#else
  p.argc = 1;
  p.tail = skipToken(cmd);
#if HL_RUNFILES
  for (Dword n = 256;; n *= 2) {
    auto path = a.get<wchar_t>(n);
    Dword used = GetModuleFileNameW(0, path, n);
    if (!used || n >= 0x80000000)
      fail("cannot locate launcher");
    if (used < n) {
      p.exe = utf8(a, path);
      break;
    }
  }
#endif
#if HL_RUNFILES || HL_ENV || HL_SEARCH
  auto block = GetEnvironmentStringsW();
  if (!block)
    fail("cannot read environment");
  Buffer env;
  for (Wide it = block; *it; it++) {
    Str s = utf8(a, it);
    env.push(a, &s, sizeof(s));
    while (*it)
      ++it;
  }
  Str end = nullptr;
  env.push(a, &end, sizeof(end));
  p.env = (Str *)env.data;
#endif
#endif
  run(p);
}
