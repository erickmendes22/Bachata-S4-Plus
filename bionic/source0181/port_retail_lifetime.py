"""Keep real image ownership and the DRIVECLUB mutex ABI in the shared core.

BS4-20261211-D61598FC: write-watch overflow. A texture-cache page has one
PageManager watch while any registered image owns it. Track the exact owner
ranges separately and emit only first/last owner protection transitions.
The buffer tracker and its existing assertions are unchanged.
BS4-20261211-7D90D55D: the last saved FEX syscall is mutex_unlock; that is
not proof of the JIT fault's exact RIP. Match the donor's null-handle
contract regardless, without masking an unrelated guest fault.
"""
from pathlib import Path
import re
import shutil


def apply(root: Path) -> None:
    cache = root / "src/video_core/texture_cache"
    shutil.copyfile(Path(__file__).with_name("retail_renderer") / "image_page_owners.h",
                    cache / "image_page_owners.h")

    def edit(path, old, new, count=1):
        text = path.read_text()
        if text.count(old) != count:
            raise ValueError(f"Retail lifetime anchor changed in {path}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    header = cache / "texture_cache.h"
    edit(header, '#include "video_core/texture_cache/image_identity_cache.h"',
         '#include "video_core/texture_cache/image_identity_cache.h"\n'
         '#include "video_core/texture_cache/image_page_owners.h"')
    edit(header, "    struct EldenRegistry {",
         "    struct EldenRegistry {\n        ImagePageOwners page_owners;")
    edit(header, "    void TrackImage(ImageId image_id);",
         "    void UpdateImageWatchers(Image& image, VAddr address, u64 size, bool track);\n"
         "    void TrackImage(ImageId image_id);")
    path = cache / "texture_cache.cpp"
    text = path.read_text()
    for method in ("TrackImage", "TrackImageHead", "TrackImageTail", "UntrackImage",
                   "UntrackImageHead", "UntrackImageTail"):
        start = text.index(f"void TextureCache::{method}(ImageId image_id) {{")
        stop = text.index("\n}", start) + 2
        body = text[start:stop]
        body, n = re.subn(r"tracker\.UpdatePageWatchers\(([^;]+?),\s*PageOp::(Track|Untrack)\);",
                          lambda m: "UpdateImageWatchers(image, " + m[1] +
                          (", true);" if m[2] == "Track" else ", false);"), body)
        if n != 1:
            raise ValueError(f"Expected one watcher transition in {method}, got {n}")
        text = text[:start] + body + text[stop:]
    path.write_text(text)
    edit(path, "void TextureCache::TrackImage(ImageId image_id) {", """void TextureCache::UpdateImageWatchers(Image& image, VAddr address, u64 size, bool track) {
    if (!elden_registry) {
        tracker.UpdatePageWatchers(address, size, track ? PageOp::Track : PageOp::Untrack);
        return;
    }
    // Called under the same texture registry lock as the original transition.
    // The current image tracking fields describe exactly the desired coverage.
    elden_registry->page_owners.Sync(image.image_uid, image.track_addr, image.track_addr_end,
        [this](VAddr first, u64 bytes, bool add) {
            tracker.UpdatePageWatchers(first, bytes, add ? PageOp::Track : PageOp::Untrack);
        });
}

void TextureCache::TrackImage(ImageId image_id) {""")
    edit(path, """void TextureCache::UnregisterImage(ImageId image_id) {
    Image& image = slot_images[image_id];""",
         """void TextureCache::UnregisterImage(ImageId image_id) {
    Image& image = slot_images[image_id];
    ASSERT_MSG(!elden_registry || !elden_registry->page_owners.HasOwner(image.image_uid),
               "Unregistering image with a live page owner: uid={}", image.image_uid);""")
    # Retain the original watcher overflow checks. Identify whether any
    # remaining overflow originates in a buffer or image update.
    pages = root / "src/video_core/page_manager.cpp"
    edit(pages, "            const auto new_perms = state->Update(write_op);",
         """            ASSERT_MSG(write_op != PageOp::Track || state->num_write_watchers < 255,
                       "Image watcher overflow page={:#x} addr={:#x} size={:#x}",
                       page << PM_PAGE_BITS, addr, size);
            const auto new_perms = state->Update(write_op);""")
    edit(pages, "            const auto new_perms = state->Update(write_op, update_write, read_op, update_read);",
         """            ASSERT_MSG(!update_write || write_op != PageOp::Track || state->num_write_watchers < 255,
                       "Buffer watcher overflow base={:#x} offset_page={}", base_addr, page);
            const auto new_perms = state->Update(write_op, update_write, read_op, update_read);""")

    # The donor's runtime_mutex.c checks the mutex pointer before dereference
    # and returns EINVAL (translated by the existing ORBIS wrapper).
    mutex = root / "src/core/libraries/kernel/threads/mutex.cpp"
    source = mutex.read_text()
    pattern = r"(#define CHECK_AND_INIT_MUTEX[^\n]*\\\n)"
    source, n = re.subn(pattern, lambda m: m[1] +
                         "    if (!mutex) return POSIX_EINVAL; \\\n", source)
    if n != 1:
        raise ValueError("Mutex static initialization macro changed")
    for name in ("MutexInit", "InitStatic", "posix_pthread_mutex_init",
                 "scePthreadMutexInit", "posix_pthread_mutex_destroy",
                 "posix_pthread_mutex_unlock"):
        pattern = r"(\b" + name + r"\([^;{}]*?\)\s*\{)"
        # Restrict to definitions, not invocation followed by a block.
        pattern = r"(^[^\n]*\b(?:s32|int)\s+(?:PS4_SYSV_ABI\s+)?" + name + r"\([^;{}]*?\)\s*\{)"
        source, n = re.subn(pattern, lambda m: m[1] +
                              "\n    if (!mutex) return POSIX_EINVAL;", source, flags=re.M)
        if n != 1:
            raise ValueError(f"Mutex ABI definition changed: {name}, {n}")
    mutex.write_text(source)
