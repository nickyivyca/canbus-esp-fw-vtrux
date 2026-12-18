# host_target.sh -- sourced by baseline_host_run.sh, gi_host_run.sh, shim_wire_probe.sh,
# shim_7f3_probe.sh and the emulated suite's B15host (through baseline_host_run.sh): where
# their host commands run, and the run's copy they run in.
# Gen-inhibit tester, 2026-11-12 (the probes and B15host the same day, gen-inhibit
# reviewer, after the first two).
#
# THE LOCAL MODE (gen-inhibit reviewer, 2026-11-12, approving the Linux leftovers'
# finding): the bench host is madhouse-debian, both scripts' REMOTE defaults to it,
# and madhouse-debian cannot ssh to itself ("Host key verification failed"), so on the
# bench host both scripts stopped at their first ssh. When REMOTE names this host, the
# same commands run here without ssh, and the run's record says local mode and names
# the host, so a run here never reads as a remote one.
#
# THE REMOTE MODE IS RETIRED (gen-inhibit reviewer, 2026-12-17, on the user's order that
# no harness or tool writes the home folder). Every settings file named madhouse-debian,
# so the ssh path had no user, and the copies the scripts made under ~ on the "remote"
# (since the local mode, this host's home folder) were never removed: 211 items, about
# 6 GB. A REMOTE that does not name this host is refused (exit 2), as an empty REMOTE
# or one with shell characters is.
#
# REMOTE names this host when its host part (after any user@) is this machine's
# hostname, short or full (any case), localhost, 127.0.0.1 or ::1, and its user part,
# if any, is this user. An ssh alias for this host is not looked up: it is refused.
#
# THE RUN'S COPY (2026-12-17). host_copy makes it fresh in the worktree's scratch/, at
# <worktree>/scratch/gen-inhibit-host/<name>, and host_copy_end removes it; each script
# calls host_copy_end from its EXIT trap, so the copy goes when the run ends, pass, fail
# or refusal (AGENTS.md "Removing scratch"). GI_HOST_COPY instead names a copy its
# caller made (a probe that syncs a tree with gi_host_run.sh and then works in it): an
# empty folder under a scratch/ folder, which this run fills and does not remove.
#
# A host command runs as an ssh command did: `bash -c "<command>"`, from the run's
# copy, with stdin, stdout, stderr and the exit status passed through, and an
# environment holding only HOME, USER, LOGNAME, PATH and LANG, and PYTHONUSERBASE when it is
# set (2026-12-17: a test runs the scripts with HOME a fresh empty folder, to show that
# nothing is written there, and keeps Python's user packages, cantools among them, with
# PYTHONUSERBASE at the real ones). A run then sees none of
# this shell's exports (REVERSE_IT_DIR above all, which the scripts export in the
# command where it is needed), as the record of every earlier run had it. HOST_BASH
# names the shell (default bash), so a test can stand in for it.

# host_target: from $REMOTE, set HOST_LOCAL (1) and HOST_MODE, the record's line.
# Returns 2, setting neither, when REMOTE is not a host name or not this host.
host_target() {
  case "$REMOTE" in
    "" | *[!A-Za-z0-9@._:-]*)
      echo "REMOTE=$REMOTE is not a host name (letters, digits and @ . _ : - only)" >&2
      return 2 ;;
  esac
  local user="" host="$REMOTE" me n here=0
  case "$REMOTE" in *@*) user="${REMOTE%@*}"; host="${REMOTE##*@}" ;; esac
  me="$(hostname)"
  if [ -z "$user" ] || [ "$user" = "$(id -un)" ]; then
    for n in "$me" "$(hostname -s 2>/dev/null)" "$(hostname -f 2>/dev/null)" localhost 127.0.0.1 ::1; do
      if [ -n "$n" ] && [ "${host,,}" = "${n,,}" ]; then here=1; break; fi
    done
  fi
  if [ "$here" != 1 ]; then
    echo "REMOTE=$REMOTE is not this host ($me): the remote mode is retired (2026-12-17), so every host run is on this host" >&2
    return 2
  fi
  HOST_LOCAL=1
  HOST_MODE="local mode: REMOTE=$REMOTE names this host, $me; the commands run here without ssh"
}

# host_copy <worktree> <name>: set HOST_COPY to the run's copy, HOST_CQ to it quoted as
# one word of a command, and HOST_OWN to 1 when this run made it (and removes it at its
# end) or 0 for GI_HOST_COPY's. Returns 2, making nothing, on a GI_HOST_COPY that is not
# an empty folder under a scratch/ folder, or a worktree with no scratch/ to put it in.
host_copy() {
  if [ -n "${GI_HOST_COPY:-}" ]; then
    case "$GI_HOST_COPY" in
      /*/scratch/?*) ;;
      *) echo "GI_HOST_COPY=$GI_HOST_COPY is not a folder under a scratch/ folder" >&2; return 2 ;;
    esac
    if [ ! -d "$GI_HOST_COPY" ] || [ -n "$(ls -A "$GI_HOST_COPY")" ]; then
      echo "GI_HOST_COPY=$GI_HOST_COPY is not an empty folder" >&2
      return 2
    fi
    HOST_COPY="$GI_HOST_COPY"
    HOST_OWN=0
  else
    [ -n "$1" ] && [ -n "$2" ] || { echo "host_copy: no worktree or no name" >&2; return 2; }
    HOST_COPY="$1/scratch/gen-inhibit-host/$2"
    HOST_OWN=1
    rm -rf "$HOST_COPY" && mkdir -p "$HOST_COPY" || { HOST_OWN=0; return 2; }
  fi
  printf -v HOST_CQ %q "$HOST_COPY"
}

# host_copy_end: remove the run's own copy (read-only files made writable first, as a
# pinned checkout's are), and scratch/gen-inhibit-host/ with it once empty. A copy it
# cannot remove is printed with the reason. GI_HOST_COPY's is left to its caller. Every
# command is guarded: it runs from an EXIT trap, where a script's set -e still acts, so an
# unguarded failure (a parent folder another run still uses) would change the exit status.
host_copy_end() {
  [ "${HOST_OWN:-0}" = 1 ] && [ -n "${HOST_COPY:-}" ] || return 0
  chmod -R u+w "$HOST_COPY" 2>/dev/null || true
  rm -rf "$HOST_COPY" || echo "the run's copy $HOST_COPY was not removed (above)" >&2
  rmdir "$(dirname "$HOST_COPY")" 2>/dev/null || true
  HOST_OWN=0
  return 0
}

# on_host <command>: run one host command, here, from the run's copy.
on_host() {
  [ "${HOST_LOCAL:-0}" = 1 ] || { echo "on_host: host_target has not passed" >&2; return 2; }
  [ -n "${HOST_COPY:-}" ] && [ -d "$HOST_COPY" ] || { echo "on_host: no run copy (host_copy)" >&2; return 2; }
  (cd "$HOST_COPY" && env -i HOME="$HOME" USER="${USER:-}" LOGNAME="${LOGNAME:-}" PATH="$PATH" \
    LANG="${LANG:-C.UTF-8}" ${PYTHONUSERBASE:+PYTHONUSERBASE="$PYTHONUSERBASE"} "${HOST_BASH:-bash}" -c "$1")
}
