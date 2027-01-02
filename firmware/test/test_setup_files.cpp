#include <cntrl/setup_files.h>
#include "filesystem.h"
#include <cassert>

int main(int argc, char **argv) {
    assert(argc == 2);
    TestFileSystem filesystem(argv[1]);
    TestFile reader(filesystem), writer(filesystem);
    cntrl::SetupFiles storage(filesystem, reader, writer);
    assert(!storage.available()); storage.ready = true;
    assert(storage.available());
    storage.choose("example");
    const uint8_t bytes[] = {1, 2, 3, 4};
    assert(storage.begin(1)); assert(storage.write(bytes, sizeof(bytes)));
    assert(storage.flush());
    const uint8_t replacement = 9;
    assert(storage.patch(1, &replacement, 1));
    assert(storage.write(bytes, sizeof(bytes))); // Patch does not alter append position.
    assert(storage.finish()); assert(storage.size(1) == 8);
    uint8_t copied[8]; assert(storage.read(1, 0, copied, sizeof(copied)));
    assert(copied[0] == 1 && copied[1] == 9 && copied[4] == 1);
    assert(!storage.write(bytes, sizeof(bytes)));
}
