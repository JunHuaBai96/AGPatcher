from dataclasses import dataclass
import mmap
import re

ByteBuffer = bytes | bytearray | mmap.mmap


@dataclass(frozen=True)
class BinaryRule:
    name: str
    sig: re.Pattern[bytes]
    patched: re.Pattern[bytes]
    fix: bytes
    offset: int = 0
    unique: bool = False

    def scan(self, data: ByteBuffer) -> tuple[str, list[int]]:
        patched_hits = [m.start() + self.offset for m in self.patched.finditer(data)]
        if patched_hits:
            return "patched", patched_hits
        raw_hits = [m.start() + self.offset for m in self.sig.finditer(data)]
        if not raw_hits:
            raise LookupError(f"{self.name}: signature not found")
        if self.unique and len(raw_hits) > 1:
            raise LookupError(f"{self.name}: ambiguous match ({len(raw_hits)})")
        return "unpatched", raw_hits


def _rule(name: str, sig: bytes, patched: bytes, fix: bytes, offset: int = 0, unique: bool = False) -> BinaryRule:
    return BinaryRule(
        name=name,
        sig=re.compile(sig, re.S),
        patched=re.compile(patched, re.S),
        fix=fix,
        offset=offset,
        unique=unique,
    )


# Go x64 stack slot switched from disp8 to disp32 in Antigravity 2.40+
_X64_TOK_LOAD = rb"(?:\x48\x8b.\x24.|\x48\x8b[\x84\x8c\x94\x9c\xa4\xac\xb4\xbc]\x24....)"
_X64_NOP = rb"(?:\x90|\x66\x90|\x0f\x1f\x00|\x0f\x1f\x40\x00|\x0f\x1f\x44\x00\x00)?"

_ARM64_TBZ_W3 = rb"[\x03\x23\x43\x63\x83\xa3\xc3\xe3]..\x36"
_ARM64_TOK_W3 = rb"(?:....){1,2}\x03\x10\x06\xa9"
_ARM64_TBZ_W4 = rb"[\x04\x24\x44\x64\x84\xa4\xc4\xe4]..\x36"
_ARM64_TOK_W4 = rb"(?:....){1,2}\x64\x14\x06\xa9"

MANAGER_RULES: tuple[BinaryRule, ...] = (
    _rule(
        "hasValidAuth=true (x64)",
        rb"\x80\x78\x08\x00\x74." + _X64_TOK_LOAD + rb"\x48\x89.\x60",
        rb"\xc6\x40\x08\x01\x90\x90" + _X64_TOK_LOAD + rb"\x48\x89.\x60",
        b"\xc6\x40\x08\x01\x90\x90",
        unique=True,
    ),
    _rule(
        "hasValidAuth=true (arm64, w3)",
        rb"\x03\x20\x40\x39" + _ARM64_TBZ_W3 + _ARM64_TOK_W3,
        rb"\x23\x00\x80\x52\x03\x20\x00\x39" + _ARM64_TOK_W3,
        b"\x23\x00\x80\x52\x03\x20\x00\x39",
        unique=True,
    ),
    _rule(
        "hasValidAuth=true (arm64, w4)",
        rb"\x64\x20\x40\x39" + _ARM64_TBZ_W4 + _ARM64_TOK_W4,
        rb"\x24\x00\x80\x52\x64\x20\x00\x39" + _ARM64_TOK_W4,
        b"\x24\x00\x80\x52\x64\x20\x00\x39",
        unique=True,
    ),
)

CLI_X64_RULES: tuple[BinaryRule, ...] = (
    _rule(
        "eligibility screen off (x64)",
        rb"\x48\x85\xc0\x0f\x84....\x80\x78\x08\x00" + _X64_NOP + rb"\x0f\x85....",
        rb"\x48\x85\xc0\x0f\x84....\x48\x85\xc0\x90" + _X64_NOP + rb"\x0f\x85....",
        b"\x48\x85\xc0\x90",
        offset=9,
    ),
    _rule(
        "eligibility bypass (x64)",
        rb"\x49\x3b\x66\x10\x0f\x86....\x55\x48\x89\xe5\x48\x83\xec."
        rb"\x48\x85\xc0\x0f\x84....\x48\x8b\x48\x30\x90?\x48\x85\xc9\x0f\x84....",
        rb"\x31\xc0\x31\xdb\xc3\x86....\x55\x48\x89\xe5\x48\x83\xec."
        rb"\x48\x85\xc0\x0f\x84....\x48\x8b\x48\x30\x90?\x48\x85\xc9\x0f\x84....",
        b"\x31\xc0\x31\xdb\xc3",
    ),
)

CLI_ARM64_RULES: tuple[BinaryRule, ...] = (
    _rule(
        "eligibility screen off (arm64, w1)",
        rb"...\xb5...\xb4\x01\x20\x40\x39[\x01\x21\x41\x61\x81\xa1\xc1\xe1].[\x00-\x07]\x37"
        rb"...[\x94-\x97](?:\xe0\x4b\x00\xf9\xe1\x33\x00\xf9\xe2\x43\x00\xf9"
        rb"|\xe0\x4f\x00\xf9\xe1\x33\x00\xf9\xe2\x47\x00\xf9\xe3\x2f\x00\xf9)",
        rb"...\xb5...\xb4\x21\x00\x80\x52[\x01\x21\x41\x61\x81\xa1\xc1\xe1].[\x00-\x07]\x37"
        rb"...[\x94-\x97](?:\xe0\x4b\x00\xf9\xe1\x33\x00\xf9\xe2\x43\x00\xf9"
        rb"|\xe0\x4f\x00\xf9\xe1\x33\x00\xf9\xe2\x47\x00\xf9\xe3\x2f\x00\xf9)",
        b"\x21\x00\x80\x52",
        offset=8,
    ),
    _rule(
        "eligibility screen off (arm64, w4)",
        rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x04\x20\x40\x39"
        rb"[\x04\x24\x44\x64\x84\xa4\xc4\xe4].[\x00-\x07]\x37\x04\x94\x44\xa9",
        rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x24\x00\x80\x52"
        rb"[\x04\x24\x44\x64\x84\xa4\xc4\xe4].[\x00-\x07]\x37\x04\x94\x44\xa9",
        b"\x24\x00\x80\x52",
        offset=4,
    ),
    _rule(
        "eligibility screen off (arm64, w2)",
        rb"[\x01\x21\x41\x61\x81\xa1\xc1\xe1]..\xb5[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4"
        rb"\x02\x20\x40\x39[\x02\x22\x42\x62\x82\xa2\xc2\xe2].[\x00-\x07]\x37...[\x94-\x97]",
        rb"[\x01\x21\x41\x61\x81\xa1\xc1\xe1]..\xb5[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4"
        rb"\x22\x00\x80\x52[\x02\x22\x42\x62\x82\xa2\xc2\xe2].[\x00-\x07]\x37...[\x94-\x97]",
        b"\x22\x00\x80\x52",
        offset=8,
    ),
)

CLI_RULES: tuple[BinaryRule, ...] = CLI_X64_RULES + CLI_ARM64_RULES

IDE_MAIN_RE = re.compile(r"(resetIsTierGCPTos\(\),)this\.[A-Za-z_$0-9]+\.isGoogleInternal")
IDE_MAIN_DONE = "resetIsTierGCPTos(),true"

LOADER_MODERN_MARKER = "/* AGPatcher: keep patched backend */"
LOADER_MODERN_RE = re.compile(
    r"let\s+(?P<target>[A-Za-z_$][\w$]*)="
    r"(?P<override>[A-Za-z_$][\w$]*)!=null\?(?P=override):"
    r"[A-Za-z_$][\w$]*\(\),[A-Za-z_$][\w$]*="
    r"\(0,[A-Za-z_$][\w$]*\.dirname\)\((?P=target)\);"
)
LOADER_P1_ANCHOR = "outputChannel.appendLine('[INSTALL] Checking Antigravity releases...');"
LOADER_P1_RE = re.compile(
    r"(outputChannel\s*\.\s*appendLine\s*\(\s*"
    r"(['\"])\[INSTALL\]\s*Checking Antigravity releases[^'\"]*\2\s*\)\s*;?)"
)
LOADER_P1_INJECT = (
    "{const __primary=options.targetPathOverride||getInstalledTargetPath();"
    "const __candidates=[__primary,"
    "(0,path_1.join)((0,path_1.dirname)(__primary),'antigravity'+((0,path_1.extname)(__primary)||''))];"
    "for(const __p of __candidates){if(__p&&await pathExists(__p)){"
    "outputChannel.appendLine('[INSTALL] Existing binary found at '+__p+'. "
    "Skipping version check and re-download.');return __p;}}}"
)
LOADER_P2_RE = re.compile(
    r"const\s+isChannelChanged\s*=\s*manifestFetched\s*&&\s*lastInstalledUrl\s*!==\s*releaseBaseUrl\s*;"
)
LOADER_P2_DONE = "const isChannelChanged = false;"
