"""Expose the DRIVECLUB Port's font ABI through the normal FEX HLE resolver."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    libraries = root / "src/core/libraries"
    shutil.copyfile(Path(__file__).with_name("driveclub") / "font_runtime.h",
                    libraries / "font/driveclub_font_runtime.h")

    def edit(relative: str, before: str, after: str) -> None:
        file = libraries / relative
        source = file.read_text()
        if source.count(before) != 1:
            raise ValueError(f"Driveclub font registration anchor changed in {relative}")
        file.write_text(source.replace(before, after))

    edit("font/font.h", "namespace Libraries::Font {", """#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
namespace Libraries::DriveclubFont {
bool Use();
void RegisterFontFt(Core::Loader::SymbolsResolver* sym);
}
#endif

namespace Libraries::Font {""")
    edit("font/font.cpp", '#include "core/libraries/font/font.h"', """#include "core/libraries/font/font.h"
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
#include "core/libraries/font/driveclub_font_runtime.h"
#endif""")
    for file, register in (("font/font.cpp", "RegisterFont"), ("font/fontft.cpp", "RegisterFontFt")):
        edit(file, "void RegisterLib(Core::Loader::SymbolsResolver* sym) {",
             f"""void RegisterLib(Core::Loader::SymbolsResolver* sym) {{
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    if (DriveclubFont::Use()) {{
        DriveclubFont::{register}(sym);
        return;
    }}
#endif""")
    edit("libs.cpp", '#include "core/libraries/fios2/fios2.h"', """#include "core/libraries/fios2/fios2.h"
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
#include "core/libraries/font/font.h"
#include "core/libraries/font/fontft.h"
#endif""")
    edit("libs.cpp", "        Libraries::LibcInternal::ForceRegisterLib(sym);",
         """        Libraries::LibcInternal::ForceRegisterLib(sym);
        // The Port resolves both font libraries before its first module import.
        if (DriveclubFont::Use()) {
            Font::RegisterLib(sym);
            FontFt::RegisterLib(sym);
        }""")
