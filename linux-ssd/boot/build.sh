#!/usr/bin/env bash
# Build files for the removable UEFI medium. Never open an installation disk.
set -euo pipefail
if [[ $# -lt 2 || $# -gt 3 || ( $# -eq 3 && "${3:-}" != --serial ) ]]; then
    echo "Usage: bash $0 ROOTFS OUTPUT_DIRECTORY [--serial]" >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
root=$(realpath -e "$1")
out=$(realpath -e "$2")
image=$out/LINUX/system.squashfs
[[ $EUID = 0 && $root != / && -f "$root/.llm-build" &&
   -d "$root/tmp" && ! -L "$root/tmp" && $out != / && $out != "$root" &&
   $out != "$root"/* && -s "$image" && -f "$image" ]] ||
    { echo 'Need a separate Ubuntu build tree and staged LINUX/system.squashfs.' >&2; exit 1; }
[[ $(stat -c %s "$image") -lt 4294967296 ]] ||
    { echo 'system.squashfs is too large for FAT32.' >&2; exit 1; }
kernel=$(find "$root/boot" -name 'vmlinuz-*-generic' -type f -printf '%f\n' | sort -V | tail -n1)
[[ -n "$kernel" && -d "$root/lib/modules/${kernel#vmlinuz-}" ]] ||
    { echo 'Missing installed generic kernel or its modules.' >&2; exit 1; }
version=${kernel#vmlinuz-}
sha=$(sha256sum < "$image")
sha=${sha%% *}
work=$(mktemp -d "$root/tmp/llmssd.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cfg=$work/conf
mkdir -p "$cfg"/{scripts,hooks,conf.d} "$out/EFI/BOOT"

# This private configuration is only used here. The SSD's own initrd keeps
# Ubuntu's regular boot path and does not include the removable media script.
cp "$root/etc/initramfs-tools/initramfs.conf" "$cfg/"
cat >"$cfg/conf.d/zz-llmssd" <<'END'
MODULES=list
BUSYBOX=y
RESUME=none
FSTYPE=vfat
END
cp "$src/modules" "$cfg/modules"
install -m 0755 "$src/hook" "$cfg/hooks/llmssd"
sed "s/@ROOT_SHA256@/$sha/g" "$src/llmssd" >"$cfg/scripts/llmssd"
tmp=${work#"$root"}
bash "$src/../build/in-root" "$root" /usr/sbin/mkinitramfs \
    -d "$tmp/conf" -o "$tmp/initrd" -c zstd -l 3 "$version"
[[ -s "$work/initrd" && $(stat -c %s "$work/initrd") -lt 4294967296 ]]

serial=
if [[ ${3:-} == --serial ]]; then
    serial='console=ttyS0,115200'
fi
sed "s/@SERIAL@/$serial/g" "$src/grub.cfg" >"$work/grub.cfg"
grub-script-check "$work/grub.cfg"
modules='part_gpt part_msdos fat normal regexp test search search_fs_file probe echo boot linux efi_gop gzio'
grub-mkstandalone -O x86_64-efi --locales='' --fonts='' --themes='' \
    --modules="$modules" --install-modules="memdisk tar $modules" \
    -o "$work/BOOTX64.EFI" "boot/grub/grub.cfg=$work/grub.cfg"
grub-file --is-x86_64-efi "$work/BOOTX64.EFI"
install -m 0644 "$root/boot/$kernel" "$out/LINUX/vmlinuz"
install -m 0644 "$work/initrd" "$out/LINUX/initrd"
printf '%s\n' "$sha" >"$out/LINUX/medium.id"
install -m 0644 "$work/BOOTX64.EFI" "$out/EFI/BOOT/BOOTX64.EFI"
echo "Built Linux installer for $version and root image $sha"
