import subprocess,sys,tempfile
from pathlib import Path
from patch_frontend import CLASS,OLD
from patch_fex_backend import FEX, GET_BACKEND, METHOD, patch_resolver
with tempfile.TemporaryDirectory() as d:
    p=Path(d)/CLASS
    p.parent.mkdir(parents=True)
    p.write_text(".method static constructor <clinit>()V\n"+OLD+"\n.end method\n")
    subprocess.run([sys.executable,str(Path(__file__).with_name("patch_frontend.py")),d],check=True)
    assert p.read_text().count(".method public static final loadCoreAndSetupJNI(Z)V")==1
    assert subprocess.run([sys.executable,str(Path(__file__).with_name("patch_frontend.py")),d]).returncode!=0
print("SMALI_PATCH_REGRESSION_PASS")

original = (f"{METHOD}\n"
            "    .locals 0\n"
            f"    invoke-virtual {{p2}}, {GET_BACKEND}\n"
            f"    invoke-virtual {{p1}}, {GET_BACKEND}\n"
            f"    sget-object p0, {FEX}\n"
            "    return-object p0\n"
            ".end method\n")
patched = patch_resolver(original)
assert patched == (f"{METHOD}\n    .locals 1\n\n"
                   f"    sget-object v0, {FEX}\n\n    return-object v0\n.end method\n")
for incompatible in (patched, original + original, original.replace("{p2}", "{p0}")):
    try:
        patch_resolver(incompatible)
    except ValueError:
        continue
    raise AssertionError("The FEX patch accepted an unexpected backend resolver")
print("FEX_BACKEND_OVERRIDE_REGRESSION_PASS")
