#!/bin/sh
set -eu
cd "$(dirname "$0")"
level=${1:-1}
if [ "$#" -gt 1 ]; then
    echo "Usage: $0 [1|2|3]" >&2
    exit 2
fi
case "$level" in
    1) source=main.S; output=build/timer ;;
    2|3) source=level"$level".S; output=build/timer-level"$level" ;;
    *) echo "Usage: $0 [1|2|3]" >&2; exit 2 ;;
esac
mkdir -p build
avr-gcc -mmcu=atmega8 -x assembler-with-cpp -nostdlib -nostartfiles \
    -Wl,--fatal-warnings "$source" -o "$output.elf"
avr-objcopy -O ihex -R .eeprom "$output.elf" "$output.hex"
avr-size -C --mcu=atmega8 "$output.elf"
