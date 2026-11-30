# Recover the microscope Pi

Use this procedure to rebuild the microscope from a blank microSD card. The reference system is a Raspberry Pi 4 with a CSI-connected IMX477 camera, Raspberry Pi OS Trixie (64-bit desktop), and a Mac connected to the Pi's Ethernet network. A separate computer prepares the card. The Pi can complete its first boot without a display, keyboard or internet connection.

## Prepare a card

1. With the Pi powered off, check that the camera ribbon is seated. For a failed card, use a replacement. Writing an OS image erases the selected target. Use Raspberry Pi Imager on any computer with a card reader, or keep an imaged spare with the microscope.
2. Download this repository or clone it on the computer preparing the card. Choose the current **64-bit Raspberry Pi OS with desktop** for the Pi 4. The exact reference image used on this microscope was the [30 November 2026 Trixie image](https://downloads.raspberrypi.com/raspios_arm64/images/raspios_arm64-2026-11-30/2026-11-30-raspios-trixie-arm64.img.xz). Its compressed SHA-256 is `f3bbec1ef9f0303d9bbb4e67f5cf5ce3ec05b07606919d2895f0feac04344577`. [Official OS downloads](https://www.raspberrypi.com/software/operating-systems/)
3. Write and verify the image with Imager. Skip Imager's OS customisation for this procedure. Reinsert the card if Imager ejects it, and locate its FAT partition, normally `/Volumes/bootfs` on macOS.
4. From the repository root, generate the first-boot files. Replace `YOUR_PI_ACCOUNT` with the new account name you want on the Pi and supply your own SSH **public** key file. The new account has passwordless sudo for administration and uses SSH key authentication. The generator also embeds this checkout's recorder, so installation works offline.

```sh
BOOT=/Volumes/bootfs
SEED=$(mktemp -d)
python3 recovery/make-user-data.py \
    --user YOUR_PI_ACCOUNT --public-key ~/.ssh/id_ed25519.pub \
    > "$SEED/user-data" &&
    test -f "$BOOT/config.txt" && test -f "$BOOT/meta-data" &&
    cp "$SEED/user-data" recovery/network-config "$BOOT/"
```

5. Eject the card cleanly, insert it into the Pi, attach Ethernet and power it on. Allow several minutes for first boot. The expected hostname is `pi-motic`. The seed enables SSH, installs `/usr/local/bin/microscope-capture`, and requests DHCP and link-local addressing on Ethernet. [Raspberry Pi cloud-init documentation](https://www.raspberrypi.com/news/cloud-init-on-raspberry-pi-os/)

## Connect from a Mac

Plug the Mac's Ethernet adapter and the Pi into the same switch, or connect them directly. Use `pi-motic.local` on that link. For a routed lab network, use the DNS name assigned by the network administrator. A replacement board may need its own Ethernet MAC registered for a DHCP lease.

Add this entry to your own `~/.ssh/config`, substituting your **Pi** account name. For an existing Pi, ask an administrator to add your public key to your Pi account first.

```sshconfig
Host pi-motic
    HostName pi-motic.local
    User YOUR_PI_ACCOUNT
```

Run `ssh pi-motic hostname`. The expected reply is `pi-motic`. A fresh installation generates a new SSH host key. Verify its fingerprint via the Pi console or a trusted administrator (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the Pi). If your Mac reports a changed key after replacement, remove the obsolete entry for that verified hostname with `ssh-keygen -R pi-motic.local`, then reconnect.

If Bonjour discovery fails, use the Ethernet IP shown by `hostname -I` on the Pi or by the lab's DHCP lease record. For a link-local IPv6 address, include the Mac's Ethernet interface suffix, for example `%enX`. Find the actual interface with `networksetup -listallhardwareports`. When putting a scoped IPv6 address in an OpenSSH `HostName` directive, write `%%enX` there.

## Set the clock and update packages

The Pi 4 can lose track of time while powered off. On an offline Pi, copy the time from a Mac whose clock is correct. The saved timestamp gives systemd a lower bound for its clock on a later boot.

```sh
date -u +%s | ssh pi-motic 'read -r t && sudo -n date -u -s "@$t" && sudo -n touch /var/lib/systemd/timesync/clock'
```

With internet access on the Pi, run `sudo apt-get update` and `sudo apt-get full-upgrade` on it. If only the Mac has internet, run the following from this checkout on the Mac. The helper opens temporary IPv6 loopback forwards on the Pi for the stock Trixie HTTP repositories at `deb.debian.org` (including Debian security) and `archive.raspberrypi.com`. APT verifies signed indexes and packages as usual. The forwards close at the end of each command.

```sh
./recovery/apt-via-mac update
./recovery/apt-via-mac full-upgrade
```

For an alternative SSH destination, put `--host user@hostname` before the APT command. If the capture packages are missing, run `./recovery/apt-via-mac install python3-picamera2 rpicam-apps-core`. If an update requests a reboot, reboot the Pi and reconnect before testing the camera.

## Verify the camera

Run these from the Mac. Use fresh filenames on repeated tests.

```sh
ssh pi-motic 'uname -m; rpicam-hello --list-cameras'
ssh pi-motic 'microscope-capture first-frame.jpg'
ssh pi-motic 'microscope-capture first-video.mp4 --seconds 3'
scp pi-motic:first-frame.jpg pi-motic:first-video.mp4 .
open first-frame.jpg
```

The Pi 4 should report `aarch64` and an `imx477` sensor with a 4056 × 3040 full-resolution mode. Open the video to verify playback, then launch [Live microscope.command](../Live%20microscope.command) on the Mac to check focus. If the camera list is empty, power down before inspecting the ribbon. The stock Trixie image uses `camera_auto_detect=1` in `/boot/firmware/config.txt`.

Restore any experiment recordings and objective-specific calibration measurements from your research backups. For a replacement camera or changed optics, check the scale with a stage micrometer.
