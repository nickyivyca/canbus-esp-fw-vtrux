"""A board's bootloader, built from its settings (shared/boards SPEC B8, B9).

    python -B -m vtrux_build bootloader BOARD --tag TAG --out DIR
    python -B -m vtrux_build bootloader --folder BOARD_DIR --out DIR

Each board's component, shared/boards/<board>/, holds one bootloader,
bootloader.bin, and the settings it is built from (B8):

    sdkconfig.board       what the hardware fixes (B3.1): the target, the
                          flash size, frequency and mode, the partition
                          table. The bootloader takes them from here.
    sdkconfig.bootloader  the bootloader's own settings (B8): rollback, the
                          log level, no build date, no RTC reserve, no
                          anti-rollback, secure boot or flash encryption,
                          and the console. It must not name an option
                          sdkconfig.board names, so the flash settings are
                          only the board's.

Both files hold only lines ESP-IDF writes in an sdkconfig: `CONFIG_X=value`,
`# CONFIG_X is not set`, comments and blank lines. Any other line, or an
option named twice, is refused.

--tag builds from the tag's checkout, ../shared-<TAG>/ beside the root of
the git worktree the command runs in, as pin.py finds a pinned checkout
(R23). B9: the bootloader is built from a tag's read-only checkout. Before
the build, and again after it, it is refused unless the checkout's HEAD is
the commit the tag marks, and the board's folder holds exactly the commit's
files, with their bytes and modes, and no other file but those the
checkout's committed .gitignore files list (pin.py's own checks). The build
writes nothing into the checkout.

--folder builds from a board folder as it is on disk, with no checks on
where it came from. It is how a new bootloader.bin is made before its tag
exists. Its output says it is not from a tag.

In order, each refusal an exit:

  1. the board's name (--tag) is a plain folder name; the checkout checks
     above (--tag); both settings files read, and neither names an option
     the other names;
  2. the IDF environment check (R32, idfenv.py);
  3. --out is a new or empty folder, outside the board's folder and, with
     --tag, outside the checkout;
  4. in --out, a project with an empty app_main (project/), and the board's
     partition table at the path sdkconfig.board names, since the configure
     reads it;
  5. `idf.py --no-ccache -C project -B build -D SDKCONFIG=build/sdkconfig
     -D SDKCONFIG_DEFAULTS=<sdkconfig.board>;<sdkconfig.bootloader>
     -D IDF_TARGET=<target> reconfigure`, in the environment a release
     build gets (R24, buildenv.py), which has no date: the bootloader
     carries no build date or time (B8);
  6. the ESP-IDF version the configure reports is exactly v5.4.2 (B9,
     IDF_VERSION), as R33 reads it for a release build;
  7. every option the two files name is in the configured sdkconfig with
     the files' value. An option set to a value must be there with it; an
     option the files leave not set must be there as not set. So a
     misspelt name, or a value the configure changed, is refused;
  8. `idf.py ... bootloader` with the same options, which builds the
     bootloader alone;
  9. build/bootloader/bootloader.bin is an ESP image (magic 0xE9) for the
     board's chip;
 10. it is copied to <out>/bootloader.bin, and <out>/bootloader.json
     records the board, where it was built from, the ESP-IDF version, its
     size and its SHA-256.

The check that the build is byte-identical to the committed bootloader.bin
(B9) is not made here: it is the tester's build check. An ESP-IDF version
change is made here, in IDF_VERSION, and the bootloaders are rebuilt at a
new tag (B9).
"""

import hashlib
import json
import os
import re
import shutil

from . import buildenv, idfenv, pin
from .builddir import BuildDir, BuildDirError
from .release import Refused, idf_runner, ok, say

IDF_VERSION = "5.4.2"            # B9: the bootloaders' ESP-IDF version
BOARD_SETTINGS = "sdkconfig.board"
BOOT_SETTINGS = "sdkconfig.bootloader"
BOOT_BIN = "bootloader.bin"
RECORD = "bootloader.json"
BOARDS = "shared/boards"
NOT_SET = None                    # the value of "# CONFIG_X is not set"

# ESP-IDF's image header: magic, then the chip id at offset 12 (LE 16-bit).
IMAGE_MAGIC = 0xE9
CHIP_IDS = {"esp32": 0, "esp32s2": 2, "esp32c3": 5, "esp32s3": 9,
            "esp32c2": 12, "esp32c6": 13, "esp32h2": 16}

_SET = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=(.*)$")
_UNSET = re.compile(r"^# (CONFIG_[A-Za-z0-9_]+) is not set$")
_BOARD = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")

PROJECT_CMAKE = """\
# Written by vtrux_build.bootloader: a project with no code of its own,
# configured only to build a board's bootloader (shared/boards B9).
cmake_minimum_required(VERSION 3.16)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(vtrux_bootloader)
"""
MAIN_CMAKE = 'idf_component_register(SRCS "main.c")\n'
MAIN_C = "void app_main(void)\n{\n}\n"


def read_settings(path):
    """{option: value} of an sdkconfig-form file, in file order: the text
    after "=" for `CONFIG_X=value`, NOT_SET for `# CONFIG_X is not set`.
    Refused on a line of any other form, or an option named twice."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise Refused("%s cannot be read: %s (B8)" % (path, e))
    out = {}
    for n, line in enumerate(lines, 1):
        m = _SET.match(line)
        u = _UNSET.match(line)
        if m:
            name, value = m.group(1), m.group(2)
        elif u:
            name, value = u.group(1), NOT_SET
        elif not line.strip() or line.startswith("#"):
            continue
        else:
            raise Refused("%s line %d is not an sdkconfig line "
                          "(CONFIG_X=value, \"# CONFIG_X is not set\", a "
                          "comment or a blank line): %r (B8)"
                          % (path, n, line))
        if name in out:
            raise Refused("%s names %s twice (line %d) (B8)" % (path, name, n))
        out[name] = value
    return out


def _unquote(value, path, name):
    if value is None or len(value) < 2 or value[0] != '"' or value[-1] != '"':
        raise Refused("%s gives %s as %r, not a quoted string (B8)"
                      % (path, name, value))
    return value[1:-1]


def settings(board_dir):
    """(board options, bootloader options, target, partition table path
    from the project root or None) of the board folder. Refused if either
    file is missing or malformed, if the bootloader's file names an option
    the board's names, or if the board's names no target."""
    bpath = os.path.join(board_dir, BOARD_SETTINGS)
    lpath = os.path.join(board_dir, BOOT_SETTINGS)
    for p in (bpath, lpath):
        if not os.path.isfile(p):
            raise Refused("%s does not exist: a board's bootloader is built "
                          "from its %s and %s (B8)"
                          % (p, BOARD_SETTINGS, BOOT_SETTINGS))
    board = read_settings(bpath)
    boot = read_settings(lpath)
    both = [n for n in boot if n in board]
    if both:
        raise Refused("%s names %s, which %s names: the bootloader takes "
                      "what the hardware fixes from the board's settings "
                      "only (B8)" % (lpath, ", ".join(both), BOARD_SETTINGS))
    if "CONFIG_IDF_TARGET" not in board:
        raise Refused("%s names no CONFIG_IDF_TARGET (B3.1)" % bpath)
    target = _unquote(board["CONFIG_IDF_TARGET"], bpath, "CONFIG_IDF_TARGET")
    if target not in CHIP_IDS:
        raise Refused("%s names the target %r, which this tool has no chip "
                      "id for" % (bpath, target))
    table = None
    if board.get("CONFIG_PARTITION_TABLE_CUSTOM") == "y":
        table = _unquote(board.get("CONFIG_PARTITION_TABLE_CUSTOM_FILENAME"),
                         bpath, "CONFIG_PARTITION_TABLE_CUSTOM_FILENAME")
        parts = table.replace("\\", "/").split("/")
        if (os.path.isabs(table) or not table
                or any(p in ("", ".", "..") for p in parts)):
            raise Refused("%s names the partition table %r: a path inside "
                          "the project, with no . or .. (B8)" % (bpath, table))
    return board, boot, target, table


def _inside(path, folder):
    path = os.path.normcase(os.path.realpath(path))
    folder = os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:
        return False


def from_tag(where, tag, board):
    """The board's folder in the checkout of tag, after pin.py's checks of
    it: (folder, checkout, commit). Refused if any does not hold."""
    if not isinstance(board, str) or not _BOARD.match(board):
        raise Refused("%r is not a board's name: a folder name below %s/ "
                      "(B9)" % (board, BOARDS))
    component = "%s/%s" % (BOARDS, board)
    try:
        pin.tag_name(tag, "--tag")
        checkout, top = pin.checkout_dir(where, tag)
        if not os.path.isdir(checkout):
            raise pin.PinError("the checkout %s does not exist. Create it, "
                               "detached at the tag, with:\n    %s"
                               % (checkout, pin.create_command(top, tag)))
        commit = check_checkout(checkout, tag, component)
    except pin.PinError as e:
        raise Refused("%s (B9)" % e)
    return os.path.join(checkout, *component.split("/")), checkout, commit


def check_checkout(checkout, tag, component):
    """The commit tag marks, if checkout's HEAD is it, the commit has the
    component's folder, and the folder holds exactly the commit's files
    (pin.py's checks); else pin.PinError."""
    rc, tagged = pin._git(checkout, "rev-parse", "--verify", "--quiet",
                          "refs/tags/%s^{commit}" % tag)
    if rc != 0 or not tagged:
        raise pin.PinError("the checkout %s's repository has no tag %r; a "
                           "bootloader is built from a tag (B9)"
                           % (checkout, tag))
    rc, head = pin._git(checkout, "rev-parse", "--verify", "HEAD")
    if rc != 0 or head != tagged:
        raise pin.PinError("the checkout %s is at %s, and the tag %s marks %s"
                           % (checkout, head or "(unreadable)", tag, tagged))
    entry = pin.tree(checkout, head).get(component)
    if entry is None or entry[1] != "tree":
        raise pin.PinError("%s has no folder %s at %s" % (checkout, component,
                                                          head))
    changed = pin.tracked_differences(checkout, head, component)
    if changed:
        raise pin.PinError("%d file(s) git tracks under %s differ on disk "
                           "from the tag's commit %s:\n%s"
                           % (len(changed), component, head,
                              pin._listed(changed)))
    extra = pin.untracked_files(checkout, head, component)
    if extra:
        raise pin.PinError("%s holds %d file(s) the tag's commit does not, "
                           "beyond those its committed .gitignore files "
                           "list:\n%s" % (component, len(extra),
                                          pin._listed(extra)))
    return head


def _out_folder(out_dir, board_dir, checkout):
    out = os.path.abspath(out_dir)
    if os.path.lexists(out):
        if not os.path.isdir(out) or os.listdir(out):
            raise Refused("--out %s exists and is not an empty folder: a "
                          "bootloader is built in a new folder" % out)
    for keep, what in ((board_dir, "the board's folder"),
                       (checkout, "the tag's checkout")):
        if keep and _inside(out, keep):
            raise Refused("--out %s is inside %s %s, which the build does not "
                          "write into (B9)" % (out, what, keep))
    return out


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _project(out, board_dir, table):
    """<out>/project/: the empty project, with the board's partition table
    at the path its settings name."""
    proj = os.path.join(out, "project")
    _write(os.path.join(proj, "CMakeLists.txt"), PROJECT_CMAKE)
    _write(os.path.join(proj, "main", "CMakeLists.txt"), MAIN_CMAKE)
    _write(os.path.join(proj, "main", "main.c"), MAIN_C)
    if table is not None:
        src = os.path.join(board_dir, os.path.basename(table))
        if not os.path.isfile(src):
            raise Refused("%s names the partition table %s, and the board's "
                          "folder has no %s" % (BOARD_SETTINGS, table, src))
        dst = os.path.join(proj, *table.replace("\\", "/").split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    return proj


def check_idf(build_dir, version):
    """B9: the ESP-IDF version the configure reports (git_revision in
    build/project_description.json) is exactly "v" and version, with no
    suffix."""
    wanted = "v" + version
    try:
        got = BuildDir(build_dir).description().get("git_revision")
    except BuildDirError as e:
        raise Refused("after the reconfigure, the ESP-IDF version cannot be "
                      "read: %s (B9)" % e)
    if got != wanted:
        raise Refused("after the reconfigure, the configure reports ESP-IDF "
                      "%r, and the bootloaders are built with exactly %s "
                      "(B9). Export the shell for that ESP-IDF, at its tag, "
                      "with no changes" % (got, wanted))
    ok("configured IDF version (B9)", got)


def check_in_effect(sdkconfig, wanted):
    """Every option in wanted ({option: value or NOT_SET}) is in the
    configured sdkconfig with that value: refused if any is missing or
    differs."""
    try:
        got = read_settings(sdkconfig)
    except Refused as e:
        raise Refused("the configured sdkconfig cannot be read: %s" % e)
    bad = []
    for name, value in wanted.items():
        if name not in got:
            bad.append("%s: not in the configured sdkconfig (a misspelt "
                       "name, or an option ESP-IDF does not show)" % name)
        elif got[name] != value:
            bad.append("%s: %s in the configured sdkconfig, and the "
                       "settings give %s"
                       % (name, "not set" if got[name] is NOT_SET else got[name],
                          "not set" if value is NOT_SET else value))
    if bad:
        raise Refused("%d of the board's settings are not in effect after "
                      "the reconfigure (B8):\n%s"
                      % (len(bad), "\n".join("    " + b for b in bad)))
    ok("settings in effect (B8)", "%d options, as the two files give them"
       % len(wanted))


def check_image(path, target):
    """(size, sha256) of the built bootloader, refused unless it is an ESP
    image for target's chip."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise Refused("the build gave no bootloader: %s" % e)
    if len(data) < 24 or data[0] != IMAGE_MAGIC:
        raise Refused("%s is not an ESP image (no 0x%02X magic)"
                      % (path, IMAGE_MAGIC))
    chip = int.from_bytes(data[12:14], "little")
    if chip != CHIP_IDS[target]:
        raise Refused("%s is for chip id %d, and the board's target %s is "
                      "chip id %d" % (path, chip, target, CHIP_IDS[target]))
    return len(data), hashlib.sha256(data).hexdigest()


def build(board_dir, out_dir, origin, checkout=None, idf=None,
          idf_version=IDF_VERSION, after=None):
    """Builds the bootloader of the board folder board_dir in out_dir.
    origin is what the record says it was built from. checkout, if given,
    is the tag's checkout, which out_dir must not be inside. idf replaces
    the idf.py runner (tests); after, if given, runs after the build (the
    tag's checks again). Returns the record. Raises Refused."""
    board_dir = os.path.abspath(board_dir)
    board, boot, target, table = settings(board_dir)
    ok("settings (B8)", "%s: %d options; %s: %d options; target %s"
       % (BOARD_SETTINGS, len(board), BOOT_SETTINGS, len(boot), target))
    try:
        idfenv.check()
    except idfenv.EnvError as e:
        raise Refused(str(e))
    ok("IDF environment (R32)", os.environ.get("IDF_TOOLS_PATH", ""))
    out = _out_folder(out_dir, board_dir, checkout)
    os.makedirs(out, exist_ok=True)
    proj = _project(out, board_dir, table)
    if idf is None:
        idf = idf_runner(proj)
    env, passed, _ = buildenv.environment()
    ok("environment (R24)", "%d passed: %s" % (len(passed), " ".join(passed)))
    bdir = os.path.join(out, "build")
    sdkconfig = os.path.join(bdir, "sdkconfig")
    args = ["--no-ccache", "-B", bdir,
            "-D", "SDKCONFIG=%s" % sdkconfig,
            "-D", "SDKCONFIG_DEFAULTS=%s;%s"
            % (os.path.join(board_dir, BOARD_SETTINGS),
               os.path.join(board_dir, BOOT_SETTINGS)),
            "-D", "IDF_TARGET=%s" % target]
    say("\nidf.py %s reconfigure ..." % " ".join(args))
    rc = idf(args + ["reconfigure"], env)
    if rc != 0:
        raise Refused("idf.py reconfigure failed (exit %d)" % rc)
    check_idf(bdir, idf_version)
    wanted = dict(board)
    wanted.update(boot)
    check_in_effect(sdkconfig, wanted)
    say("\nidf.py %s bootloader ..." % " ".join(args))
    rc = idf(args + ["bootloader"], env)
    if rc != 0:
        raise Refused("idf.py bootloader failed (exit %d)" % rc)
    built = os.path.join(bdir, "bootloader", BOOT_BIN)
    size, sha = check_image(built, target)
    if after is not None:
        after()
    dest = os.path.join(out, BOOT_BIN)
    shutil.copyfile(built, dest)
    rec = {"board": os.path.basename(board_dir), "built_from": origin,
           "idf_version": "v" + idf_version, "target": target,
           "size": size, "sha256": sha, "file": dest}
    _write(os.path.join(out, RECORD), json.dumps(rec, indent=2,
                                                 sort_keys=True) + "\n")
    ok("bootloader", "%s, %d bytes, sha256 %s" % (dest, size, sha))
    return rec


def main(args, idf=None, where=None):
    """The bootloader command. idf replaces the idf.py runner and where the
    current folder (tests)."""
    say("=" * 72)
    say("BOARD BOOTLOADER (shared/boards SPEC B8, B9)")
    say("=" * 72)
    try:
        if (args.tag is None) == (args.folder is None):
            raise Refused("give BOARD with --tag TAG, or --folder BOARD_DIR "
                          "alone")
        if args.folder is not None:
            if args.board is not None:
                raise Refused("--folder takes no BOARD: the folder is the "
                              "board")
            say("NOT FROM A TAG: built from the folder %s as it is on disk"
                % os.path.abspath(args.folder))
            rec = build(args.folder, args.out,
                        {"folder": os.path.abspath(args.folder)}, idf=idf)
        else:
            folder, checkout, commit = from_tag(where or os.getcwd(),
                                                args.tag, args.board)
            component = "%s/%s" % (BOARDS, args.board)
            ok("tag's checkout (B9)", "%s at %s, %s as committed"
               % (args.tag, commit[:12], component))

            def again():
                try:
                    check_checkout(checkout, args.tag, component)
                except pin.PinError as e:
                    raise Refused("after the build: %s (B9)" % e)
                ok("tag's checkout unchanged (B9)", "after the build")
            rec = build(folder, args.out,
                        {"tag": args.tag, "commit": commit,
                         "component": component},
                        checkout=checkout, idf=idf, after=again)
    except Refused as e:
        say("\nREFUSED: %s" % e)
        return 1
    say("\nBUILT: %s" % rec["file"])
    return 0
