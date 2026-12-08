#!/usr/bin/env bash
# How the host_bridge tests are built on the shared vehicle port (port step
# 2b; tester, 2026-11-08), in one place, for run.sh and for the harness
# checks that build a host_bridge test from a copy (l2_mutations.sh,
# load_order_mutations.sh (hold_mutations.sh until 2026-12-07),
# rx_order_prefix_control.sh, tx_fail_banking_mutation.sh,
# switch_discard_witness.py; conformance_mutations.sh and
# rx_hook_mutations.sh until 2026-12-02): a second hand-kept source or include list is
# how a check ends up building something other than what run.sh builds.
# (Acceptance run accept_2b_..._b467, 2026-11-10: conformance, hold and
# rx-hook mutations kept their own lists, missed the shared include folders
# idf_host.cpp needs, and their controls did not build. Since then each
# test's sources come from hb_test_inputs, which run.sh uses too.)
#
# Sourced:
#   . l2_build.sh
#   hb_shared || exit 2     the shared folders, or a refusal (rc 2). First
#                           ../../shared_pin.py idf-match: the
#                           shared/twai_port, shared/can_port and (since the
#                           charger port's adoption) shared/mcp2515_port pins
#                           are one tag, the versions main/idf_component.yml
#                           takes, or nothing is built. Then:
#                           HB_SH  the TWAI driver fake, shared/twai_port/test:
#                                  TWAI_FAKE_DIR if set, else the pinned
#                                  checkout's (shared_pin.py where
#                                  shared/twai_port)
#                           HB_TP  twai_port: HB_SH/.., or the pinned one
#                           HB_CP  can_port: HB_SH/../../can_port (the same
#                                  checkout, so the same tag), or the pinned
#                                  one (where shared/can_port)
#                           HB_DG  shared/diag, the status frames' packer
#                                  and build-id read (diag schema 5, spec
#                                  8.2, user 2026-11-23): the pinned one
#                                  (where shared/diag), at its own tag
#                           HB_MP  shared/mcp2515_port, the charger port, and
#                                  its test/, the MCP2515 fake (M14):
#                                  HB_SH/../../mcp2515_port, or the pinned
#                                  one (where shared/mcp2515_port)
#                           HB_INC_SHARED  their include folders, after a
#                                  build's own (-I <host_bridge> -I <main>)
#                           HB_C_SRCS  name:path of each C source
#                           HB_C_DEFS  the -D flags of every C source
#                           HB_MC_SRCS, HB_MC_INC, HB_MC_DEFS  the charger
#                                  port's and the MCP2515 fake's C sources,
#                                  with their own include path and flags
#                           HB_TWAI_RENAMES, HB_MCP_RENAMES  the -D renames
#                                  that let the two fakes link together
#                                  (idf_join.cpp)
#   hb_c_objs OBJ HB FW     each C source compiled once, as C (gcc -std=c11),
#                           with HB_C_DEFS (HB_MC_SRCS with theirs),
#                           to OBJ/<name>.o, with HB and FW first on the
#                           include path, and FW's intp_diag_table.c, the
#                           table generated from the DBC (schema 5), to
#                           OBJ/intp_diag_table.o; prints "<name> (C,
#                           <path>) DID NOT BUILD" for one that does not and
#                           returns 1. A copy of main/ for FW holds its .c
#                           files too.
#   HB_FW_L2                main/'s sources of the whole bridge, as
#                           test_l2_bridge links them (main/CMakeLists.txt's
#                           bridge variant)
#   hb_test_inputs NAME B FW OBJ
#                           what host_bridge test NAME is built from, B the
#                           folder the tests and stand-ins are built from, FW
#                           the main/ folder, OBJ hb_c_objs's folder; sets
#                           HB_T_SRCS (the test, the fake's C++ interface,
#                           every non-test .cpp in B, and the test's main/
#                           sources), HB_T_OBJS (the C objects it links) and
#                           HB_T_DEFS (its -D flags). Compile them with
#                           -I B -I FW "${HB_INC_SHARED[@]}".
#
# Run:
#   bash l2_build.sh OUT HB FW [g++ args]
#     builds test_l2_bridge from HB (a host_bridge folder) and FW (a main/
#     folder) into OUT, with the C objects in OUT.obj/, and -DINTP_NO_SERIAL=1
#     as run.sh builds it (the truck image's code path), plus any further
#     g++ arguments. Exit 0 built, 1 did not build, 2 refused (no shared
#     folders).

HB_BUILD_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Since the charger port's adoption (port stage (b); the charge-interposer
# reviewer, 2026-12-02) the charger port is shared/mcp2515_port behind
# can_port, set up by main/charger_port.h, a header: no main/ source of its
# own. Its C files are HB_MC_SRCS below.
HB_FW_L2=(main.cpp vehicle_port.cpp port_view.cpp machine.cpp)

hb_shared() {
  local pin="$HB_BUILD_HERE/../../shared_pin.py"
  # The pins are the firmware's versions (shared_pin.py idf-match), or
  # nothing is built.
  python3 "$pin" idf-match >&2 || {
    echo "refused: the shared/twai_port and shared/can_port pins are not the" \
         "versions firmware/main/idf_component.yml takes" >&2
    return 2
  }
  HB_SH="${TWAI_FAKE_DIR:-}"
  if [ -z "$HB_SH" ]; then
    HB_TP="$(python3 "$pin" where shared/twai_port)" &&
      HB_CP="$(python3 "$pin" where shared/can_port)" || {
      echo "no shared twai_port and can_port (set TWAI_FAKE_DIR to" \
           "<checkout>/shared/twai_port/test, or create the pinned checkout)" >&2
      return 2
    }
    HB_SH="$HB_TP/test"
  else
    HB_TP="$HB_SH/.."
    HB_CP="$HB_SH/../../can_port"
  fi
  local f
  for f in "$HB_SH/twai_fake.c" "$HB_SH/cpp/twai_fake.cpp" "$HB_TP/twai_port.c" \
           "$HB_TP/twai_port_ll_esp32s3.c" "$HB_TP/include/twai_port.h" \
           "$HB_CP/can_port.c" "$HB_CP/include/can_port.h"; do
    if [ ! -f "$f" ]; then
      echo "$f is missing: TWAI_FAKE_DIR names the shared fake's folder," \
           "<checkout>/shared/twai_port/test, of a checkout that also holds" \
           "shared/can_port" >&2
      return 2
    fi
  done
  # shared/diag at its own tag (schema 5), always the pinned checkout's:
  # TWAI_FAKE_DIR names only the fake's checkout
  HB_DG="$(python3 "$pin" where shared/diag)" || {
    echo "no shared diag (create the pinned checkout: shared_pin.py where" \
         "shared/diag)" >&2
    return 2
  }
  for f in "$HB_DG/diag_pack.c" "$HB_DG/diag_build_id.c" \
           "$HB_DG/include/diag_pack.h" "$HB_DG/include/diag_build_id.h"; do
    if [ ! -f "$f" ]; then
      echo "$f is missing from the pinned shared/diag" >&2
      return 2
    fi
  done
  # shared/mcp2515_port, the charger port, and its test/ folder, the one host
  # fake of the MCP2515 (mcp2515_port M14): from the same checkout as the
  # TWAI fake when TWAI_FAKE_DIR names one, else the pinned one (where
  # shared/mcp2515_port, at the tag of the other two: idf-match)
  if [ -n "${TWAI_FAKE_DIR:-}" ]; then
    HB_MP="$HB_SH/../../mcp2515_port"
  else
    HB_MP="$(python3 "$pin" where shared/mcp2515_port)" || {
      echo "no shared mcp2515_port (create the pinned checkout: shared_pin.py" \
           "where shared/mcp2515_port)" >&2
      return 2
    }
  fi
  for f in "$HB_MP/mcp2515_port.c" "$HB_MP/mcp2515_port_restart.c" \
           "$HB_MP/include/mcp2515_port.h" "$HB_MP/test/mcp2515_fake.c" \
           "$HB_MP/test/mcp_fake_idf.c" "$HB_MP/test/mcp2515_fake.h" \
           "$HB_MP/test/mcp_fake_idf.h"; do
    if [ ! -f "$f" ]; then
      echo "$f is missing from shared/mcp2515_port" >&2
      return 2
    fi
  done
  HB_INC_SHARED=(-I "$HB_SH/include" -I "$HB_SH/host" -I "$HB_SH/cpp"
                 -I "$HB_TP/include" -I "$HB_CP/include" -I "$HB_DG/include"
                 -I "$HB_MP/include" -I "$HB_MP")
  # The fake's headers are reached as "test/mcp2515_fake.h" and
  # "test/mcp_fake_idf.h" through -I "$HB_MP": this folder's own
  # mcp2515_fake.h (the register map conformance.cpp and the c12_bench image
  # include) has the same name, and a quoted include from this folder finds
  # this folder's first.
  # The S3's register file, as the X2's image compiles it, with the
  # host-only TWAI_PORT_HOST_SWITCH=1, as shared/twai_port/test builds its
  # switch cases: it makes the S3 file report the kept-driver switch
  # supported (twai_port T14) on the T10 fake, and nothing else (T8 and T12
  # stay as the file has them). Without it, twai_port_setup() refuses a
  # kept_driver_switch config and every L2 boot is a failed start (the
  # charge-interposer reviewer, 2026-12-01, for the bridge's T14 adoption).
  # An ESP-IDF build that sets it stops (twai_port_ll.h).
  # diag_build_id.c reads esp_app_get_description(), which this folder's
  # esp_app_desc.cpp gives (HOST_L2_BUILD_ID).
  HB_C_DEFS=(-DTWAI_PORT_HOST_SWITCH=1)
  # TWO FAKES IN ONE BUILD (the clash, tester 2026-12-02). The TWAI fake
  # and the MCP2515 fake's ESP-IDF side each define esp_rom_delay_us(),
  # esp_cpu_stall(), esp_cpu_unstall(), esp_cpu_get_core_id() and (weak)
  # esp_timer_get_time(). Each fake is compiled with those five renamed
  # (hb_twai_* and hb_mcp_*), and idf_join.cpp in this folder defines the
  # real names once: the busy wait and the timer are the TWAI fake's, whose
  # clock is the MCP2515 fake's (host_clock.cpp: hostclock::joinTwai()), and
  # a stall reaches both fakes. The MCP2515 fake's board calls are renamed
  # too (hb_mcp_board_*), so board_fake.cpp is the one board. Nothing else
  # clashes: REG_READ and the logs are per source, through each fake's own
  # host headers.
  local r
  HB_TWAI_RENAMES=() HB_MCP_RENAMES=()
  for r in esp_rom_delay_us:rom_delay_us esp_cpu_stall:cpu_stall \
           esp_cpu_unstall:cpu_unstall esp_cpu_get_core_id:cpu_get_core_id \
           esp_timer_get_time:timer_get_time; do
    HB_TWAI_RENAMES+=("-D${r%%:*}=hb_twai_${r#*:}")
    HB_MCP_RENAMES+=("-D${r%%:*}=hb_mcp_${r#*:}")
  done
  for r in board_can_ports board_can_kind board_spi_can; do
    HB_MCP_RENAMES+=("-D$r=hb_mcp_$r")
  done
  HB_C_SRCS=("twai_fake:$HB_SH/twai_fake.c" "twai_port:$HB_TP/twai_port.c"
             "twai_port_ll:$HB_TP/twai_port_ll_esp32s3.c"
             "can_port:$HB_CP/can_port.c" "diag_pack:$HB_DG/diag_pack.c"
             "diag_build_id:$HB_DG/diag_build_id.c")
  # The charger port's C files and the MCP2515 fake, each built as
  # shared/mcp2515_port/test's Makefile builds the port's cases: its host/
  # headers first, MCP_FAKE_TARGET 0 (the S3), the TWAI fake's include/ for
  # driver/twai.h. The witness build (MCP2515_PORT_ORDER_WITNESS, a bench
  # image's switch, M14) is a second object of the port, for the one test
  # that links it.
  HB_MC_INC=(-I "$HB_MP/test/host" -I "$HB_MP/test" -I "$HB_MP/include"
             -I "$HB_MP" -I "$HB_SH/include" -I "$HB_CP/include")
  HB_MC_DEFS=(-DMCP_FAKE_TARGET=0)
  HB_MC_SRCS=("mcp2515_port:$HB_MP/mcp2515_port.c:"
              "mcp2515_port_restart:$HB_MP/mcp2515_port_restart.c:"
              "mcp2515_port_witness:$HB_MP/mcp2515_port.c:-DMCP2515_PORT_ORDER_WITNESS=1"
              "mcp2515_fake:$HB_MP/test/mcp2515_fake.c:"
              "mcp_fake_idf:$HB_MP/test/mcp_fake_idf.c:mcp")
  return 0
}

hb_c_objs() {
  local obj="$1" hb="$2" fw="$3" c rc=0
  mkdir -p "$obj" || return 1
  local ren name rest path extra
  for c in "${HB_C_SRCS[@]}"; do
    rm -f "$obj/${c%%:*}.o"
    ren=()
    [ "${c%%:*}" = twai_fake ] && ren=("${HB_TWAI_RENAMES[@]}")
    if ! gcc -std=c11 -O2 -Wall -Wextra "${HB_C_DEFS[@]}" ${ren[@]+"${ren[@]}"} \
         -I "$hb" -I "$fw" "${HB_INC_SHARED[@]}" -c -o "$obj/${c%%:*}.o" "${c#*:}"; then
      echo "${c%%:*} (C, ${c#*:}) DID NOT BUILD"
      rc=1
    fi
  done
  # the charger port and the MCP2515 fake: "name:path:extra", extra empty,
  # "mcp" (the fake's ESP-IDF side, with its renames) or one -D flag
  for c in "${HB_MC_SRCS[@]}"; do
    name="${c%%:*}" rest="${c#*:}"
    path="${rest%%:*}" extra="${rest#*:}"
    rm -f "$obj/$name.o"
    ren=()
    if [ "$extra" = mcp ]; then
      ren=("${HB_MCP_RENAMES[@]}")
    elif [ -n "$extra" ]; then
      ren=("$extra")
    fi
    if ! gcc -std=c11 -O2 -Wall -Wextra "${HB_MC_DEFS[@]}" ${ren[@]+"${ren[@]}"} \
         "${HB_MC_INC[@]}" -c -o "$obj/$name.o" "$path"; then
      echo "$name (C, $path) DID NOT BUILD"
      rc=1
    fi
  done
  # main/'s generated table (schema 5), from FW, so a copy of main/ builds
  # its own
  rm -f "$obj/intp_diag_table.o"
  if ! gcc -std=c11 -O2 -Wall -Wextra "${HB_C_DEFS[@]}" -I "$hb" -I "$fw" \
       "${HB_INC_SHARED[@]}" -c -o "$obj/intp_diag_table.o" "$fw/intp_diag_table.c"; then
    echo "intp_diag_table (C, $fw/intp_diag_table.c) DID NOT BUILD"
    rc=1
  fi
  return $rc
}

hb_test_inputs() {
  local name="$1" b="$2" fw="$3" obj="$4" f
  # Glob our stand-ins rather than list them: a hand-kept source list going
  # stale is how the gen-inhibit session built against old headers three
  # times without noticing. Every test links both fakes (as every test linked
  # our own fakes before 2b): the TWAI fake's C object and its C++
  # interface, and the MCP2515 fake, chip and ESP-IDF side (since the charger
  # port's adoption; idf_join.cpp and host_clock.cpp, globbed below, join
  # them).
  HB_T_SRCS=("$b/$name.cpp" "$HB_SH/cpp/twai_fake.cpp")
  HB_T_OBJS=("$obj/twai_fake.o" "$obj/mcp2515_fake.o" "$obj/mcp_fake_idf.o")
  HB_T_DEFS=()
  for f in "$b"/*.cpp; do
    case "$(basename "$f")" in test_*) continue ;; esac
    HB_T_SRCS+=("$f")
  done
  # Both ports' C components, which the tests that build the bridge link:
  # twai_port, can_port, and since the charger port's adoption
  # mcp2515_port (its restart stop with it, as the component builds it).
  local port_objs=("$obj/twai_port.o" "$obj/twai_port_ll.o" "$obj/can_port.o"
                   "$obj/mcp2515_port.o" "$obj/mcp2515_port_restart.o")
  # What machine.cpp packs the status frames with (schema 5), and main.cpp's
  # build-id read
  local diag_objs=("$obj/diag_pack.o" "$obj/intp_diag_table.o"
                   "$obj/diag_build_id.o")
  # The ports' firmware side: vehicle_port.cpp sets twai_port up and
  # registers it with can_port, port_view.cpp is how the bridge reaches a
  # port by its index, and charger_port.h (a header) registers mcp2515_port
  # with can_port (main/CMakeLists.txt).
  local ports=("$fw/vehicle_port.cpp" "$fw/port_view.cpp")
  # Firmware sources are listed per test.
  case "$name" in
    # The CanPort contract, for both ports: each one's PortView through
    # can_port (the vehicle port since port step 2b, the charger port since
    # its adoption).
    test_canport_contract)
      HB_T_SRCS+=("${ports[@]}")
      HB_T_OBJS+=("${port_objs[@]}")
      ;;
    # The completion-order witness, mcp2515_port's own since the adoption
    # (MCP2515_PORT_ORDER_WITNESS, mcp2515_port M14): the only host build of
    # the port with it, through can_port. One firmware variant sets it,
    # witness (the bench's order-witness image); shared/mcp2515_port's
    # build-switch table (shared/tools R20) refuses it in a release image.
    test_order_witness)
      HB_T_SRCS+=("$fw/port_view.cpp")
      HB_T_OBJS+=("$obj/twai_port.o" "$obj/twai_port_ll.o" "$obj/can_port.o"
                  "$obj/mcp2515_port_witness.o" "$obj/mcp2515_port_restart.o")
      HB_T_DEFS+=(-DMCP2515_PORT_ORDER_WITNESS=1)
      ;;
    # Spec 8.3's event-line form. The test #includes main.cpp itself (to
    # reach its static reportEvents() and core without a src change), so
    # main.cpp is NOT listed; built WITH serial, through board_io.h's
    # console, which board_io_host.cpp (globbed above) captures. Until the
    # Arduino removal (spec 9) the capture was Arduino.h's Serial, under
    # -DHOST_SERIAL_CAPTURE=1, retired with it.
    test_event_layout)
      HB_T_SRCS+=("${ports[@]}" "$fw/machine.cpp")
      HB_T_OBJS+=("${port_objs[@]}" "${diag_objs[@]}")
      ;;
    # L2 is the whole bridge: main.cpp itself, both ports and the core.
    # Built with INTP_NO_SERIAL so it is the TRUCK image's code path --
    # the one that actually goes in the vehicle, and the one whose
    # `intp_serial` bit reads 0 on the wire.
    test_l2_bridge)
      for f in "${HB_FW_L2[@]}"; do HB_T_SRCS+=("$fw/$f"); done
      HB_T_OBJS+=("${port_objs[@]}" "${diag_objs[@]}")
      HB_T_DEFS+=(-DINTP_NO_SERIAL=1)
      ;;
  esac
  return 0
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  set -u
  if [ "$#" -lt 3 ]; then
    echo "usage: l2_build.sh OUT HB FW [g++ args]" >&2
    exit 2
  fi
  out="$1" hb="$2" fw="$3"
  shift 3
  hb_shared || exit 2
  rm -f "$out"
  hb_c_objs "$out.obj" "$hb" "$fw" || exit 1
  hb_test_inputs test_l2_bridge "$hb" "$fw" "$out.obj"
  g++ -std=c++11 -O2 -Wall -Wextra -I "$hb" -I "$fw" "${HB_INC_SHARED[@]}" \
      "${HB_T_DEFS[@]}" "$@" -o "$out" "${HB_T_SRCS[@]}" "${HB_T_OBJS[@]}" || exit 1
  [ -x "$out" ] || exit 1
  exit 0
fi
