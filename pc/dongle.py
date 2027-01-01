"""PhoneDongle PC client: audio -> phone, input and Bluetooth files <- phone."""
import argparse, socket, subprocess, threading, time
from pathlib import Path

import numpy as np
import soundcard as sc
from pynput import keyboard, mouse

PORT = 27183
RATE = 48000
PHONE_DIRS = ["/sdcard/Download/Bluetooth", "/sdcard/bluetooth"]

# Android keycode -> Windows virtual key
VK = {19: 0x26, 20: 0x28, 21: 0x25, 22: 0x27, 55: 0xBC, 56: 0xBE, 57: 0xA4, 58: 0xA5,
      59: 0xA0, 60: 0xA1, 61: 0x09, 62: 0x20, 66: 0x0D, 67: 0x08, 68: 0xC0, 69: 0xBD,
      70: 0xBB, 71: 0xDB, 72: 0xDD, 73: 0xDC, 74: 0xBA, 75: 0xDE, 76: 0xBF, 92: 0x21,
      93: 0x22, 111: 0x1B, 112: 0x2E, 113: 0xA2, 114: 0xA3, 115: 0x14, 117: 0x5B,
      118: 0x5C, 122: 0x24, 123: 0x23, 124: 0x2D}
VK.update({29 + i: 0x41 + i for i in range(26)})   # A-Z
VK.update({7 + i: 0x30 + i for i in range(10)})    # 0-9
VK.update({131 + i: 0x70 + i for i in range(12)})  # F1-F12

# Android gamepad keycode -> XInput button bit
PAD = {96: 0x1000, 97: 0x2000, 99: 0x4000, 100: 0x8000, 102: 0x0100, 103: 0x0200,
       106: 0x0040, 107: 0x0080, 108: 0x0010, 109: 0x0020, 110: 0x0400}
HAT = {"up": 1, "down": 2, "left": 4, "right": 8}


class Input:
    def __init__(self):
        self.kb, self.ms = keyboard.Controller(), mouse.Controller()
        self.keys, self.buttons, self.pad = set(), set(), None

    def gamepad(self):
        if self.pad is None:
            try:
                import vgamepad
                self.pad = vgamepad.VX360Gamepad()
            except Exception as e:
                print("Gamepad disabled:", e)
                self.pad = False
        return self.pad

    def handle(self, line):
        kind, *a = line.split()
        if kind == "k" and int(a[0]) in VK:
            key, down = keyboard.KeyCode.from_vk(VK[int(a[0])]), a[1] == "1"
            (self.kb.press if down else self.kb.release)(key)
            (self.keys.add if down else self.keys.discard)(key)
        elif kind == "m":
            self.ms.move(int(float(a[0])), int(float(a[1])))
        elif kind == "s":
            self.ms.scroll(0, int(float(a[0])))
        elif kind == "b":
            btn = {"1": mouse.Button.left, "2": mouse.Button.right, "4": mouse.Button.middle}.get(a[0])
            if btn:
                down = a[1] == "1"
                (self.ms.press if down else self.ms.release)(btn)
                (self.buttons.add if down else self.buttons.discard)(btn)
        elif kind == "g" and int(a[0]) in PAD and self.gamepad():
            fn = self.pad.press_button if a[1] == "1" else self.pad.release_button
            fn(button=PAD[int(a[0])])
            self.pad.update()
        elif kind == "a" and self.gamepad():
            lx, ly, rx, ry, lt, rt, hx, hy = map(float, a)
            self.pad.left_joystick_float(lx, -ly)
            self.pad.right_joystick_float(rx, -ry)
            self.pad.left_trigger_float(lt)
            self.pad.right_trigger_float(rt)
            on = {"up": hy < -0.5, "down": hy > 0.5, "left": hx < -0.5, "right": hx > 0.5}
            for name, bit in HAT.items():
                (self.pad.press_button if on[name] else self.pad.release_button)(button=bit)
            self.pad.update()

    def release_all(self):
        for k in self.keys:
            self.kb.release(k)
        for b in self.buttons:
            self.ms.release(b)
        self.keys.clear()
        self.buttons.clear()
        if self.pad:
            self.pad.reset()
            self.pad.update()


def adb(adb_path, *args):
    return subprocess.run([adb_path, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def list_files(a):
    found = set()
    for d in PHONE_DIRS:
        r = adb(a, "shell", "ls", "-1", d)
        if r.returncode == 0:
            found |= {f"{d}/{n}" for n in r.stdout.splitlines() if n}
    return found


def watch_files(a, dest):
    """Copy files that arrive over Bluetooth after startup."""
    dest.mkdir(parents=True, exist_ok=True)
    seen, sizes = list_files(a), {}
    while True:
        time.sleep(3)
        for f in list_files(a) - seen:
            quoted = "'" + f.replace("'", "'\\''") + "'"
            size = adb(a, "shell", "stat", "-c", "%s", quoted).stdout.strip()
            if size and sizes.get(f) == size:  # unchanged = transfer finished
                if adb(a, "pull", f, str(dest)).returncode == 0:
                    print("Received:", f.rsplit("/", 1)[-1])
                    seen.add(f)
            sizes[f] = size


def send_audio(sock):
    speaker = sc.default_speaker()
    loop = sc.get_microphone(str(speaker.name), include_loopback=True)
    with loop.recorder(samplerate=RATE, channels=2, blocksize=480) as rec:
        while True:
            data = rec.record(numframes=480)
            sock.sendall((np.clip(data, -1, 1) * 32767).astype("<i2").tobytes())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--adb", default="adb")
    p.add_argument("--no-audio", action="store_true")
    p.add_argument("--files", default=str(Path.home() / "Downloads" / "PhoneDongle"))
    args = p.parse_args()

    r = adb(args.adb, "forward", f"tcp:{PORT}", f"tcp:{PORT}")
    if r.returncode:
        raise SystemExit("adb failed: " + r.stderr)
    threading.Thread(target=watch_files, args=(args.adb, Path(args.files)), daemon=True).start()

    inp = Input()
    while True:
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=5) as s:
                s.settimeout(None)
                f = s.makefile("r", encoding="ascii")
                if f.readline().strip() != "HELLO":
                    raise OSError("app is not open")
                print("Connected")
                if not args.no_audio:
                    threading.Thread(target=lambda: safe_audio(s), daemon=True).start()
                for line in f:
                    inp.handle(line)
        except OSError as e:
            print("Waiting for phone:", e)
        finally:
            inp.release_all()
        time.sleep(2)


def safe_audio(s):
    try:
        send_audio(s)
    except Exception as e:
        print("Audio stopped:", e)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
