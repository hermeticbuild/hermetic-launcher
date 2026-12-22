#pragma once
static bool absolute(Str p) {
#ifdef _WIN32
  return (p[0] && p[1] == ':') || p[0] == '\\' || p[0] == '/';
#else
  return p[0] == '/';
#endif
}
static char *nativePath(char *p) {
#ifdef _WIN32
  for (char *q = p; *q; q++)
    if (*q == '/')
      *q = '\\';
#endif
  return p;
}
static Str joinPath(Arena &a, Str base, Str path) {
  usize n = len(base);
  if (n && base[n - 1] != '/'
#ifdef _WIN32
      && base[n - 1] != '\\'
#endif
  )
    path = a.cat("/", path);
  return nativePath(a.cat(base, path));
}
static bool directory(Arena &a, Str d) {
  return d && *d && exists(joinPath(a, d, ""));
}

// Resolve a relative symlink within the logical tree without escaping its root.
static Str relativeKey(Arena &a, Str key, usize pos, Str target) {
  char *out = a.get(add(add(pos, len(target)), 2));
  memcpy(out, key, pos);
  while (pos && out[pos - 1] != '/')
    --pos;
  if (pos)
    --pos;
  while (*target) {
    Str stop = endOf(target, '/');
    usize n = stop - target;
    if (n == 2 && target[0] == '.' && target[1] == '.') {
      if (!pos)
        return nullptr;
      while (pos && out[pos - 1] != '/')
        --pos;
      if (pos)
        --pos;
    } else if (n && !(n == 1 && *target == '.')) {
      if (pos)
        out[pos++] = '/';
      memcpy(out + pos, target, n);
      pos += n;
    }
    target = stop + (*stop != 0);
  }
  if (!pos)
    return nullptr;
  out[pos] = 0;
  return out;
}
struct Runfiles {
  Str dir = nullptr, manifest = nullptr, logical = nullptr;
  bool adjacent = false;
  Str contents = nullptr;
  usize size = 0;
  bool loadManifest(Str m) {
    Handle h = openFile(m, false);
    if (h < 0)
      return false;
#if HL_LOOKUP || HL_OWN_RUNFILES
    // The read-only view stays valid after closing the file.
    contents = mapManifest(h, size);
    bool ok = contents != nullptr;
#else
    // Export-only launchers only need a readable, nonempty manifest.
    char first;
    bool ok = transfer(h, &first, 1, false) > 0;
#endif
    closeFile(h);
    return ok;
  }
  bool select(Arena &a, Str d, Str m, bool local, Str manifestOnly = nullptr) {
#ifndef _WIN32
    // Bazel's local test runner can set RUNFILES_DIR even when it
    // materializes only the manifest. For adjacent runfiles we can
    // recognize the empty tree by the missing _repo_mapping link.
    bool tree = directory(a, d);
    if (tree && !(manifestOnly && manifestOnly[0] == '1' && !manifestOnly[1]) &&
        (!local || !exists(joinPath(a, d, "MANIFEST")) ||
         exists(joinPath(a, d, "_repo_mapping")))) {
      dir = d;
      return true;
    }
#endif
    if (m && *m && loadManifest(m)) {
      manifest = m;
#if HL_IDENTITY || HL_OWN_RUNFILES
      adjacent = local;
      if (local)
        logical = d;
      else if (absolute(m)) {
        if (suffix(m, ".runfiles_manifest"))
          logical = a.copy(m, len(m) - 9);
        else if (suffix(m, "/MANIFEST") || suffix(m, "\\MANIFEST"))
          logical = a.copy(m, len(m) - 9);
      }
#endif
      return true;
    }
#ifdef _WIN32
    bool tree = directory(a, d);
#endif
    if (tree) {
      dir = d;
      return true;
    }
    return false;
  }
#if HL_OWN_RUNFILES
#ifdef _WIN32
  static bool separator(char c) { return c == '/' || c == '\\'; }
  // NTFS names are usually case-insensitive. Fold ASCII like compareKey.
  static bool samePathChar(char c, char d) {
    auto fold = [](byte x) {
      return x == '\\' ? '/' : (x >= 'A' && x <= 'Z') ? x + 32 : int(x);
    };
    return fold(c) == fold(d);
  }
  // Drop the verbatim prefix, which manifests don't use. filePath() adds it
  // where Windows needs it.
  static Str plainPath(Arena &a, Str p) {
    if (prefix(p, "\\\\?\\")) {
      if (p[4] && p[5] == ':')
        return p + 4;
      if (prefix(p + 4, "UNC\\"))
        return a.cat("\\", p + 7);
    }
    return p;
  }
  // Resolve the links in the directory of `file`, but not a link at `file`.
  static Str physicalPath(Arena &a, Str file) {
    usize n = len(file);
    while (n && !separator(file[n - 1]))
      --n;
    // FILE_FLAG_BACKUP_SEMANTICS allows opening directories.
    Handle h = CreateFileW(filePath(a, a.copy(file, n)), 0, 7, nullptr, 3,
                           0x02000000, 0);
    if (h == -1)
      return nullptr;
    // Windows limits a path to 32767 UTF-16 units.
    auto real = a.get<wchar_t>(32768);
    Dword used = GetFinalPathNameByHandleW(h, real, 32768, 0);
    CloseHandle(h);
    if (!used || used >= 32768)
      return nullptr;
    return plainPath(a, joinPath(a, utf8(a, real), file + n));
  }
#else
  static bool separator(char c) { return c == '/'; }
  static bool samePathChar(char c, char d) { return c == d; }
#endif
  // Whether `p` starts with ".runfiles" and a separator.
  static bool endsTree(Str p) {
    Str s = ".runfiles";
    while (*s && samePathChar(*p, *s)) {
      ++p;
      ++s;
    }
    return !*s && separator(*p);
  }
  // The innermost *.runfiles directory that contains `path`.
  static Str enclosingTree(Arena &a, Str path) {
    for (usize n = len(path); n > 9; --n)
      if (endsTree(path + n - 9))
        return a.copy(path, n);
    return nullptr;
  }
  // Whether Bazel filled the tree `d`. If it makes only a manifest, the tree
  // holds that MANIFEST but no _repo_mapping.
  static bool complete(Arena &a, Str d) {
    return directory(a, d) && (!exists(joinPath(a, d, "MANIFEST")) ||
                               exists(joinPath(a, d, "_repo_mapping")));
  }
  // Whether the loaded manifest maps some runfile to exactly `path`.
  bool lists(Str path) const {
    Str limit = contents + size;
    for (Str p = contents; p < limit;) {
      Str end = p;
      while (end < limit && *end != '\n')
        ++end;
      Str q = p;
      p = end + (end < limit);
      if (q < end && end[-1] == '\r')
        --end;
      bool encoded = q < end && *q == ' ';
      q += encoded;
      // Neither form of the name contains a raw space.
      while (q < end && *q != ' ')
        ++q;
      q += q < end;
      Str rest = path;
      while (q < end && *rest &&
             samePathChar(encoded ? decode(q, end, false) : *q++, *rest))
        ++rest;
      if (q == end && !*rest)
        return true;
    }
    return false;
  }
  // Stop using the loaded manifest. On Windows the launcher waits for the
  // program, and a build can't replace a file that is still mapped.
  void dropManifest() {
#ifdef _WIN32
    UnmapViewOfFile(contents);
#endif
    manifest = nullptr;
  }
  // Use the manifest `m` only if it lists the launcher at `file` or `real`.
  bool selectListing(Arena &a, Str m, Str file, Str real) {
    if (!select(a, nullptr, m, false))
      return false;
    if (lists(file) || (real && lists(real)))
      return true;
    dropManifest();
    logical = nullptr;
    return false;
  }
  // Find the runfiles of the launcher that was started as `file`. Bazel links
  // the files of a tree to its outputs, so a resolved path would not tell which
  // tree is meant.
  bool selectOwn(Arena &a, Str *env, Str file) {
#ifdef _WIN32
    file = plainPath(a, file);
#endif
    Str beside = a.cat(file, ".runfiles");
#ifndef _WIN32
    // Windows normalizes the path itself. Elsewhere x.runfiles/../tool must
    // not match x.runfiles. The path stays as is if it climbs above the root.
    if (Str normal = relativeKey(a, "", 0, file))
      file = a.cat("/", normal);
#endif
    Str tree = enclosingTree(a, file), real = nullptr;
    bool outside = !tree;
#ifdef _WIN32
    // The path can lead through a link to a tree, or through a junction such
    // as bazel-bin, which no manifest names. Both paths have the same files
    // beside the launcher.
    if (outside && (real = physicalPath(a, file)) &&
        (tree = enclosingTree(a, real)))
      real = nullptr;
#endif
    // A caller can start a launcher in its data by the output path that its
    // manifest names. Bazel also puts that manifest into the caller's tree. It
    // is current, while runfiles beside the launcher can be missing or left
    // over from an earlier build.
    Str d = envValue(env, "RUNFILES_DIR");
    if ((outside &&
         (selectListing(a, envValue(env, "RUNFILES_MANIFEST_FILE"), file,
                        real) ||
          (d && *d &&
           selectListing(a, joinPath(a, d, "MANIFEST"), file, real)))) ||
        select(a, beside, a.cat(beside, "_manifest"), true)) {
      // Programs can depend on files beside theirs, so prefer a complete tree
      // to its manifest on Windows too.
      if (complete(a, logical)) {
        dir = logical;
        dropManifest();
      }
      return true;
    }
    dir = tree;
    return tree != nullptr;
  }
#endif
  void discover(Process &p) {
    Arena &a = p.mem;
#if !HL_OWN_RUNFILES
    if (select(a, envValue(p.env, "RUNFILES_DIR"),
               envValue(p.env, "RUNFILES_MANIFEST_FILE"), false,
               envValue(p.env, "RUNFILES_MANIFEST_ONLY")))
      return;
#endif
    Str file = p.exe ? p.exe : p.argv[0];
#ifndef _WIN32
#ifdef HL_POSIX
    // POSIX has no standard API for the original launch path. Preserve
    // symlinks and search the inherited PATH for a bare argv[0].
    if (!file || !*file)
      fail("cannot locate launcher without argv[0]");
    if (!*endOf(file, '/')) {
      for (Str path = envValue(p.env, "PATH"); path;) {
        Str end = endOf(path, ':');
        Str candidate =
            path == end ? file : a.join(path, a.cat("/", file), end - path);
        if (!access(candidate, X_OK)) {
          file = candidate;
          break;
        }
        path = *end ? end + 1 : nullptr;
      }
    }
#endif
    if (!absolute(file)) {
      for (usize n = 256;; n = add(n, n)) {
        char *buf = a.get(n);
        if (cwd(buf, n)) {
          file = joinPath(a, buf, file);
          break;
        }
      }
    }
#endif
#if HL_OWN_RUNFILES
    if (!selectOwn(a, p.env, file))
      fail("Failed to initialize runfiles. This launcher ignores inherited "
           "runfiles whose manifest does not list it: ",
           file);
#else
    Str d = a.cat(file, ".runfiles");
    if (!select(a, d, a.cat(d, "_manifest"), true))
      fail("Failed to initialize runfiles for ", file);
#endif
  }
  // A leading space marks an escaped Bazel manifest line. Only the
  // logical name escapes spaces. Both fields escape backslashes and LF.
  static char decode(Str &p, Str end, bool key) {
    char c = *p++;
    if (c == '\\' && p < end) {
      if (*p == 'b' || *p == 'n' || (key && *p == 's')) {
        char code = *p++;
        return code == 'b' ? '\\' : code == 'n' ? '\n' : ' ';
      }
    }
    return c;
  }
  Str lookup(Arena &a, Str key, usize &match, Str &record) {
    // A mapping need not end in a newline or have a readable byte after it.
    // Keep the longest TreeArtifact prefix and allocate only the winning path.
    Str limit = contents + size, value = nullptr, stop = nullptr;
    bool escaped = false;
    match = 0;
    for (Str p = contents; p < limit;) {
      Str end = p;
      while (end < limit && *end != '\n')
        ++end;
      Str q = p;
      p = end + (end < limit);
      if (q < end && end[-1] == '\r')
        --end;
      bool encoded = q < end && *q == ' ';
      q += encoded;
      usize n = 0;
      while (q < end && *q != ' ' && key[n]) {
        if ((encoded ? decode(q, end, true) : *q++) != key[n]) {
          q = end;
          break;
        }
        ++n;
      }
      if (n <= match || q == end || *q != ' ' || (key[n] && key[n] != '/'))
        continue;
      match = n;
      value = q + 1;
      stop = end;
      escaped = encoded;
      if (!key[n])
        break;
    }
    if (!value)
      return nullptr;
    record = value;
    usize tail = len(key + match) + 1;
    char *out = a.get(add(stop - value, tail)), *dest = out;
    while (value < stop)
      *dest++ = escaped ? decode(value, stop, false) : *value++;
    memcpy(dest, key + match, tail);
    return out;
  }
  Str resolve(Arena &a, Str key, Str *argv0 = nullptr) {
    if (absolute(key))
      return key;
    if (dir)
      return joinPath(a, dir, key);
#if HL_IDENTITY
    if (argv0 && logical) {
      Str identity = joinPath(a, logical, key);
      // Windows often has a sparse or absent tree even beside the stub.
#ifdef _WIN32
      if (exists(identity))
#else
      if (adjacent || exists(identity))
#endif
        *argv0 = identity;
    }
#endif
    Str current = key;
    // A repeated link is a cycle only while its suffix is untouched.
    // A longer match can consume that suffix and redirect us back to
    // the same directory with a different child (bin/cc -> bin/compiler).
    Str checkpoint = nullptr;
    usize remaining = 0, period = 1, steps = 0;
    for (;;) {
      usize match;
      Str record;
      Str target = lookup(a, current, match, record);
      if (!target)
        return key;
      if (absolute(target))
        return nativePath(const_cast<char *>(target));
#if HL_IDENTITY
      if (argv0 && logical && !adjacent && !*argv0 && !directory(a, logical))
        fail("Cannot preserve the program's runfiles path in argv[0]. Set "
             "RUNFILES_DIR or build with runfile links: ",
             key);
#endif
      usize tail = len(current + match);
      if (tail < remaining)
        checkpoint = nullptr;
      if (record == checkpoint)
        break;
      if (++steps == period) {
        checkpoint = nullptr;
        steps = 0;
        period *= 2;
      }
      if (!checkpoint) {
        checkpoint = record;
        remaining = tail;
      }
      // The target already includes the suffix. Resolve it relative
      // to the link's parent, not the requested child's parent.
      current = relativeKey(a, current, match, target);
      if (!current)
        break;
    }
    fail("invalid runfiles symlink: ", key);
  }
};
