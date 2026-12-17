// The host finalizer reads only templates from its own release.
#define HL_FINALIZER 1
#include "image.h"
#include "output.h"

struct Reader {
  Str ptr, end;
  usize argc = 0, envc = 0;
  char take() {
    if (ptr == end)
      fail("truncated configuration");
    return *ptr++;
  }
  usize string() {
    Str start = ptr;
    while (take()) {
    }
    return ptr - start - 1;
  }
  bool value(bool &lookup) {
    char tag = take();
    if (tag == 't') {
      bool reference = false;
      while (ptr != end && *ptr) {
        char type = take();
        if (type == 'r')
          reference = true;
        else if (type != 'a')
          fail("invalid template piece");
        string();
      }
      take();
      if (!reference)
        fail("template has no runfiles");
      lookup = true;
      return true;
    }
    if (tag != 'a' && tag != 'r')
      fail("invalid value type");
    if (tag == 'r')
      lookup = true;
    return string() > 256;
  }
  bool validate() {
    int flags = take();
    if (flags & ~7)
      fail("invalid configuration flags");
    bool large = flags & 4, lookup = false;
    if (ptr == end || (*ptr != 'a' && *ptr != 'r') || ptr + 1 == end || !ptr[1])
      fail("missing executable");
    while (ptr != end && *ptr) {
      large |= value(lookup);
      ++argc;
    }
    take();
    while (ptr != end && *ptr) {
      large = true;
      ++envc;
      Str name = ptr;
      string();
      if (*endOf(name, '='))
        fail("invalid environment key");
      // At most one operation can precede an environment value. The
      // ordinary type parser rejects repeated or misplaced operations.
      if (ptr != end && (*ptr == '<' || *ptr == '>'))
        ++ptr;
      value(lookup);
    }
    take();
    if (ptr != end || bool(flags & 1) != lookup)
      fail("inconsistent configuration");
    return large || argc > 10;
  }
};

[[noreturn]] static void run(Process &p) {
  Arena &a = p.mem;
  Str input = nullptr, output = nullptr, path = nullptr;
  Buffer config;
  Handle configFile = -1;
  bool exportEnv = true, verbose = false;
  int i = 1;
  auto marked = a.get<byte>(p.argc);
  memset(marked, 0, p.argc);
  int highest = -1;
  while (i < p.argc) {
    Str flag = p.argv[i++];
    if (equal(flag, "--"))
      break;
    if (equal(flag, "-v") || equal(flag, "--verbose")) {
      verbose = true;
      continue;
    }
    if (equal(flag, "--help") || equal(flag, "-h")) {
      Str help = "finalize-stub --template FILE [-o FILE] [--transform N,M] "
                 "[--export-runfiles-env true|false] -- PROGRAM ARGS...\n";
      emit(1, help, len(help));
      finish(0);
    }
    if (equal(flag, "--version")) {
      emit(1, HL_VERSION "\n", sizeof(HL_VERSION "\n") - 1);
      finish(0);
    }
    if (*flag != '-') {
      --i;
      break;
    }
    Str split = endOf(flag, '='), value;
    if (*split) {
      value = split + 1;
      flag = a.copy(flag, split - flag);
    } else if (i < p.argc)
      value = p.argv[i++];
    else
      fail("missing option value: ", flag);
    if (equal(flag, "--template") || equal(flag, "-t"))
      input = value;
    else if (equal(flag, "--output") || equal(flag, "-o"))
      output = value;
    else if (equal(flag, "--config"))
      path = value;
    else if (equal(flag, "--export-runfiles-env")) {
      if (!equal(value, "true") && !equal(value, "false"))
        fail("expected true or false");
      exportEnv = equal(value, "true");
    } else if (equal(flag, "--transform")) {
      for (;;) {
        if (*value < '0' || *value > '9')
          fail("expected argument index");
        usize index = 0;
        while (*value >= '0' && *value <= '9') {
          if (index > 0x7fffffff / 10)
            fail("argument index overflow");
          index = index * 10 + *value++ - '0';
        }
        if (index >= usize(p.argc))
          fail("argument index out of range");
        marked[index] = 1;
        if (int(index) > highest)
          highest = int(index);
        if (!*value)
          break;
        if (*value++ != ',')
          fail("invalid argument index");
      }
    } else
      fail("unknown option: ", flag);
  }
  if (!input)
    fail("--template is required");
  if (path) {
    if (i != p.argc || highest >= 0)
      fail("--config conflicts with positional arguments or --transform");
    configFile = readInput(a, config, path);
  } else {
    if (highest >= p.argc - i)
      fail("argument index out of range");
    config.put(a, (exportEnv ? 2 : 0) | (highest >= 0 ? 1 : 0));
    for (int j = 0; i < p.argc; i++, j++) {
      config.put(a, marked[j] ? 'r' : 'a');
      config.text(a, p.argv[i]);
      config.put(a, 0);
    }
    config.put(a, 0);
    config.put(a, 0);
  }
  if (!config.size)
    fail("empty configuration");
  Reader reader = {config.data, config.data + config.size};
  bool large = reader.validate();
  Image image = {a, {}};
  Handle templateFile = readInput(a, image.file, input);
  image.patch(config, large, reader.argc, reader.envc);
  if (verbose) {
    message("Finalized ");
    message(input);
    message("\n");
  }
  Handle fd = output ? openOutput(output, templateFile, configFile) : 1;
  emit(fd, image.file.data, image.file.size);
  closeFile(fd);
  finish(0);
}
