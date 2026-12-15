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
  return nativePath(a.cat(base, a.cat("/", path)));
}
static bool directory(Arena &a, Str d) {
  return d && *d && exists(nativePath(a.cat(d, "/")));
}

// Resolve a relative symlink within the logical tree without escaping its root.
static Str relativeKey(Arena &a, Str key, Str target) {
  char *out = a.get(add(add(len(key), len(target)), 2));
  usize pos = len(key);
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
  out[pos] = 0;
  return out;
}
struct Runfiles {
  Str dir = nullptr, manifest = nullptr, logical = nullptr;
  bool adjacent = false;
  Buffer contents;
  bool loadManifest(Arena &a, Str m) {
#if HL_LOOKUP
    return contents.load(a, m);
#else
    // Export-only launchers need a readable manifest, never its contents.
    Handle h = openFile(m, false);
    if (h < 0)
      return false;
    char first;
    bool ok = transfer(h, &first, 1, false) >= 0;
    closeFile(h);
    return ok;
#endif
  }
  bool select(Arena &a, Str d, Str m, bool local) {
#ifndef _WIN32
    if (directory(a, d)) {
      dir = d;
      return true;
    }
#endif
    if (m && *m && loadManifest(a, m)) {
      manifest = m;
#if HL_IDENTITY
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
    if (directory(a, d)) {
      dir = d;
      return true;
    }
#endif
    return false;
  }
  void discover(Process &p) {
    Arena &a = p.mem;
    if (select(a, envValue(p.env, "RUNFILES_DIR"),
               envValue(p.env, "RUNFILES_MANIFEST_FILE"), false))
      return;
    Str file = p.exe ? p.exe : p.argv[0];
#ifndef _WIN32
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
    Str d = a.cat(file, ".runfiles");
    if (!select(a, d, a.cat(d, "_manifest"), true))
      fail("Failed to initialize runfiles for ", file);
  }
  // Scan without allocating one string per manifest entry. The longest
  // matching directory also resolves files within a TreeArtifact.
  Str lookup(Arena &a, Str key) {
    Str value = nullptr;
    usize match = 0, size = 0;
    for (Str p = contents.data; *p;) {
      Str end = endOf(p, '\n'), q = p;
      while (q < end && *q != ' ')
        ++q;
      usize n = q - p;
      if (n > match && q < end) {
        usize i = 0;
        while (i < n && key[i] == p[i])
          ++i;
        if (i == n && (!key[n] || key[n] == '/')) {
          match = n;
          value = q + 1;
          size = end - value;
          if (size && end[-1] == '\r')
            --size;
          if (!key[n])
            break;
        }
      }
      p = end + (*end != 0);
    }
    return value ? a.join(value, key + match, size) : nullptr;
  }
  Str resolve(Arena &a, Str key, Str *argv0 = nullptr) {
    if (absolute(key))
      return key;
    if (dir)
      return joinPath(a, dir, key);
#if HL_IDENTITY
    if (argv0 && logical) {
      Str identity = joinPath(a, logical, key);
      if (adjacent || exists(identity))
        *argv0 = identity;
    }
#endif
    Str current = key;
    // No acyclic chain can have more links than the manifest has bytes.
    // Detect repeated keys sooner with Brent's cycle algorithm.
    Str checkpoint = key;
    usize period = 1, steps = 0;
    for (usize i = 0; i < contents.size; i++) {
      Str target = lookup(a, current);
      if (!target)
        return key;
      if (absolute(target))
        return nativePath(const_cast<char *>(target));
#if HL_IDENTITY
      if (argv0 && logical && !*argv0 && !directory(a, logical))
        fail("Cannot preserve the program's runfiles path in argv[0]. Set "
             "RUNFILES_DIR or build with runfile links: ",
             key);
#endif
      current = relativeKey(a, current, target);
      if (!current || equal(current, checkpoint))
        break;
      if (++steps == period) {
        checkpoint = current;
        steps = 0;
        period *= 2;
      }
    }
    fail("invalid runfiles symlink: ", key);
  }
};
