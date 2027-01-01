# Sourced by baseline_b_hand.sh and baseline_b_otagroup.sh: where an image of commit $C is, for
# the WiCAN board GI_WICAN_BOARD names (gi_board.py, 2026-12-29: the WiCAN Pro's images are other
# variants with other names). Uses the script's $PY and $A (this folder), and $W for img_dir.
#
# Port step 0c (2026-10-25) took the commit out of project_name, and the image file is named
# after it: wican-fw_obd_<C>_man[_rt|...].bin before, wican-fw_obd_man[_rt|...].bin from 0c
# on. The scripts named the first form, so they found nothing for a commit after 0c. A
# folder keeps old images too, so exactly one of the two forms must be there. The Pro's are
# wican-fw_pro_man_em[_rt|...].bin: its bench images have the engine monitor too, and gi_board.py's
# image_mark is that _em (2026-12-31). A <suffix> below is the variant's own, without it.
#
#   img_dir <image>              prints $W/build/<variant>, the board's build of one of the bench
#                                suite's images (man, rt, rxq, ...; gi_board.py's builds). With no
#                                board or no such image it prints why on stderr, prints
#                                $W/build/NO-VARIANT and returns 1.
#   img_in <folder> [<suffix>]   prints the one wican-fw_<obd|pro>_<C>_man<suffix>.bin or
#                                wican-fw_<obd|pro>_man<suffix>.bin in <folder>; with no suffix,
#                                any suffix (the variant's own: _rt, _flt, ...). With none or
#                                more than one, or no board, it prints why on stderr, prints
#                                <folder>/NO-SINGLE-IMAGE and returns 1.
#   img_auto <folder>            the same for the auto-arm image, whose name has _auto for _man.
img_dir() {
  local v
  v=$($PY -B "$A/gi_board.py" build "$1") || { echo "$W/build/NO-VARIANT"; return 1; }
  echo "$W/build/$v"
}
img_one() {   # img_one <caller> <folder> <the names looked for> <file> ...: the one file that is there
  local who=$1 d=$2 named=$3 f n=0 out=; shift 3
  for f in "$@"; do [ -f "$f" ] && { out=$f; n=$((n+1)); }; done
  if [ "$n" != 1 ]; then
    echo "$who: $n images in $d named $named (one wanted)" >&2
    echo "$d/NO-SINGLE-IMAGE"
    return 1
  fi
  echo "$out"
}
img_prefix() {   # the board's image names' start; with no board, <folder>/NO-SINGLE-IMAGE for the caller
  $PY -B "$A/gi_board.py" image_prefix || { echo "$1/NO-SINGLE-IMAGE"; return 1; }
}
img_in() {
  local d=$1 sfx=${2-*} pre mark
  pre=$(img_prefix "$d") || { echo "$pre"; return 1; }
  if [ $# -ge 2 ]; then
    mark=$($PY -B "$A/gi_board.py" image_mark) || { echo "$d/NO-SINGLE-IMAGE"; return 1; }
    sfx=$mark$sfx
    set -- "$d/$pre${C}_man$sfx.bin" "$d/${pre}man$sfx.bin"
  else
    set -- "$d/$pre${C}"_man*.bin "$d/$pre"man*.bin
  fi
  img_one img_in "$d" "$pre${C}_man$sfx.bin or ${pre}man$sfx.bin" "$@"
}
img_auto() {
  local d=$1 pre
  pre=$(img_prefix "$d") || { echo "$pre"; return 1; }
  img_one img_auto "$d" "$pre*auto*.bin" "$d/$pre"*auto*.bin
}
