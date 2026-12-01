#!/usr/bin/env python3
"""🔧 يبني فيرموير الروبوت بـ arduino-cli (في CI) — للتحديث الأوتوماتيك (robot/firmware_ota.py).

    python3 scripts/build_robot_firmware.py <out-dir>

* البريدج والكاميرا: بيتبنوا، وبيطلع `bridge.bin` و`cam.bin` و`manifest.json`
  ({board: {build, size, md5}}). الـ build = بصمة كود السكتش (sha256 لأول 12 حرف): نفس الكود ⇒
  نفس الـ build ⇒ البوردة مبتنزّلش حاجة؛ أي تعديل ⇒ build جديد ⇒ البوردات بتحدّث نفسها.
* الميجا: بتتبني بس (يتأكد إنها بتتكمبايل) — مالهاش تحديث أوتوماتيك (متوصلة بـ USB/Serial).

الـ build بيتكتب في `build_id.h` جنب السكتش وقت البناء بس (السكتش بيقراه لو موجود، وإلا "dev").
"""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / "robot" / "firmware"

OTA_BOARDS = {
    # board: (sketch folder, fqbn)
    "bridge": ("esp32_bridge", "esp32:esp32:esp32"),
    "cam": ("esp32_cam", "esp32:esp32:esp32cam"),
}
CHECK_ONLY = {"mega": ("arduino_mega_motor_control", "arduino:avr:mega:cpu=atmega2560")}
# The two app slots of partitions.csv (1.875 MB each): the size check uses this, not the board's.
APP_SLOT = 0x1E0000


def fingerprint(folder: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(folder.iterdir()):
        if f.is_file() and f.suffix in (".ino", ".h", ".cpp", ".csv") and f.name != "build_id.h":
            h.update(f.name.encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:12]


def compile_sketch(folder: Path, fqbn: str, out: Path, extra=()) -> None:
    cmd = ["arduino-cli", "compile", "--fqbn", fqbn, "--output-dir", str(out), *extra, str(folder)]
    print("$", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def main(out_dir: str) -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for board, (sketch, fqbn) in OTA_BOARDS.items():
        folder = FIRMWARE / sketch
        build = fingerprint(folder)
        header = folder / "build_id.h"
        header.write_text(f'#define FW_BUILD "{build}"\n', encoding="utf-8")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                compile_sketch(folder, fqbn, Path(tmp),
                               ["--build-property", f"upload.maximum_size={APP_SLOT}"])
                data = (Path(tmp) / f"{sketch}.ino.bin").read_bytes()
        finally:
            header.unlink(missing_ok=True)
        if len(data) > APP_SLOT:
            print(f"❌ {board}: {len(data)} bytes don't fit an app slot ({APP_SLOT})")
            return 1
        (out / f"{board}.bin").write_bytes(data)
        manifest[board] = {"build": build, "size": len(data), "md5": hashlib.md5(data).hexdigest()}
        print(f"✅ {board}: build {build}, {len(data) // 1024} KB", flush=True)
    for board, (sketch, fqbn) in CHECK_ONLY.items():
        with tempfile.TemporaryDirectory() as tmp:
            compile_sketch(FIRMWARE / sketch, fqbn, Path(tmp))
        print(f"✅ {board}: compiles", flush=True)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or not shutil.which("arduino-cli"):
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
