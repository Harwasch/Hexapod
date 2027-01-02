mkdir -p "$scratch/maps" "$scratch/tmp"
export TMPDIR="$scratch/tmp" PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4
while read -r hash file; do
    asset=${file%.jpg}
    dest="$scratch/maps/$file"
    if ! test -f "$dest"; then
        curl -fsSL "https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/$asset/${asset}_diff_2k.jpg" -o "$dest"
    fi
    echo "$hash  $dest" | sha256sum -c -
done < <(cat ../shared/scans.sha256 "${extra_maps:-/dev/null}")
hwpy build.py "$scratch" "$out" "$@"
hwpy grid.py "$grid"
../../../../../node_modules/.bin/prettier --write "$grid"
