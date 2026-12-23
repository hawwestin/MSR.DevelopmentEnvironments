# Wake-on-LAN: setup and manual testing

## What is Wake-on-LAN?

Wake-on-LAN (WOL) lets one computer wake another by sending a **magic
packet** over the network. A powered-off target still needs standby power for
its network interface to listen. The packet contains six `FF` bytes followed
by the target network card's MAC address repeated 16 times. A matching card
can signal the computer to start; the packet itself does not log in or check
that the operating system booted.

In this homelab the Raspberry Pi is the **sender** and a Proxmox node is the
**target**. The NUT coordinator sends UDP broadcast packets to the configured
network and port, using each node's `nut_wol_mac`. A manual test from the Pi
checks the same network path, but does not prove that the coordinator's
automatic recovery works.

> A WOL packet can really turn a machine on. A full test requires the target to
> be shut down first, which can interrupt guests and cluster services. Use an
> approved maintenance window, a safe shutdown procedure and a recovery plan.
> Do not shut down a production node solely to test coordinator dry-run.

## 1. Prepare the target

### Hardware and firmware

1. Connect the target's WOL-capable **wired** network card to the intended
   network and keep the target connected to standby power. WOL through Wi-Fi,
   USB adapters, or every power state is not guaranteed.
2. Enable Wake-on-LAN, power-on by PCIe/network, or an equivalent setting in
   BIOS/UEFI. Names vary by machine. Check that the card can wake from the
   actual state you will test, such as full shutdown (S5), not just sleep.
3. Keep the network switch and the Pi powered. A target with no standby power,
   a disabled switch port, or a firmware setting that cuts power in soft-off
   cannot receive the packet.

### Find the physical interface and MAC on Linux/Proxmox

On the **target**, list interfaces and IPv4 addresses:

```bash
ip -br link
ip -br -4 addr
```

For example, `enp2s0` may be a physical Ethernet interface and `vmbr0` a
Proxmox bridge. Names vary. A bridge may carry the host's IP while a physical
NIC is attached to it; the bridge's MAC is not necessarily the address of
the WOL-capable physical NIC. To see the bridge ports and inspect the physical
NIC, replace `enp2s0` below with the target's interface:

```bash
bridge link
ip link show dev enp2s0
```

The `link/ether` value is the interface's MAC address, for example
`aa:bb:cc:dd:ee:ff`. Record the MAC of the card actually connected to the
WOL network. Compare it with that node's `nut_wol_mac` in
[host_vars](../../../inventories/host_vars); the example MAC in this guide
must be replaced with yours.

### Check and enable WOL on Linux

If `ethtool` is not installed, an operator on a Debian-based target can install
it with `sudo -A apt install ethtool`. Inspect the physical NIC:

```bash
ethtool enp2s0 | grep -i wake
```

Example output:

```text
Supports Wake-on: pumbg
Wake-on: g
```

`Supports Wake-on` lists supported modes; `g` means magic packet. `Wake-on`
shows the currently enabled mode; `d` means disabled. The letters available
depend on the driver and hardware. If `g` is supported but not enabled, an
operator can enable it on the target:

```bash
sudo -A ethtool -s enp2s0 wol g
ethtool enp2s0 | grep -i wake
```

This changes the current NIC configuration and may not survive reboot,
interface restart or driver reload. Configure persistence using the target's
actual network manager or boot configuration, then verify the setting again
after a reboot. If `g` is not supported or does not stay enabled, consult the
hardware, driver and firmware documentation.

#### Persisting WOL with ifupdown

**Proxmox** running on Dell OptiPlex nodes using ifupdown, adding a `post-up` command to the
physical NIC's stanza in `/etc/network/interfaces` enabled WOL when the
interface came up:

```text
iface enp2s0 inet manual
        post-up /usr/sbin/ethtool -s enp2s0 wol g
```

Use the target's actual interface name and check the `ethtool` path with
`command -v ethtool`. Add the `post-up` line to the existing stanza rather
than replacing its other settings or creating a duplicate. This example
applies only when ifupdown manages the interface; other network managers need
their own persistence configuration.

Network configuration changes can disconnect remote access. Review them and
use a maintenance window and recovery access rather than restarting the
interface over your only SSH connection. After the interface comes up, and
again after a reboot, verify `Wake-on: g` with the `ethtool` check above.

### Windows target (optional)

In Device Manager, open the wired network adapter's properties. Depending on
the driver, enable options such as **Wake on Magic Packet** and **Allow this
device to wake the computer** under Advanced or Power Management. Firmware
and power-plan settings, including Fast Startup on some hardware, can affect
wake from shutdown. `ipconfig /all` shows adapter names and physical
addresses; select the address of the connected WOL-capable adapter. Labels and
available power states vary by driver and Windows version.

## 2. Prepare the network and sender

A broadcast packet is intended for devices on a network segment. For example,
`192.168.50.255` may be the directed broadcast address for
`192.168.50.0/24`; it is **not** correct for every network. Inspect the
sender's address and route, and use your actual subnet's broadcast address:

```bash
ip -br -4 addr
ip -4 route
```

On the Pi, compare the address and port with `wol_broadcast` and `wol_port`
in [nut_runtime.yml](../../../inventories/group_vars/all/nut_runtime.yml) and
with the deployed coordinator configuration. The example inventory uses
`192.168.50.255` and UDP port `9`. Broadcasts usually do not cross routers or
VLANs by default; routing, network isolation and sender-side firewalls can
block them. Do not assume that changing a port or opening an Internet-facing
port will solve cross-network WOL.

## 3. Send a test packet

After preparing the target and arranging an approved maintenance window, shut
it down safely and keep its standby power and network connected. From the
**Pi**, send a packet using a WOL utility. If needed, a Debian-based sender's
operator can install it with `sudo -A apt install wakeonlan`.

Replace the example broadcast address, port and MAC with your values:

```bash
wakeonlan -i 192.168.50.255 -p 9 aa:bb:cc:dd:ee:ff
```

`-i` selects the UDP destination/broadcast address and `-p` the UDP port.
Confirm the target actually powers on, becomes reachable and, for PVE,
rejoins the cluster. A command that reports a packet was sent is not proof
that the target received it or booted. Repeat individually for each node,
using that node's MAC. The [post-deployment test runbook](test-deployed.md#7-separate-wol-check)
places this check in the broader NUT workflow.

### Alternative: etherwake on the local Ethernet segment

If `etherwake` is installed on the sender, it can send a link-layer magic
packet. Choose the **sender's** interface on the target's Ethernet segment,
not the target's interface name:

```bash
sudo -A etherwake -i eth0 aa:bb:cc:dd:ee:ff
```

Replace `eth0` and the target MAC. This is a link-layer test, not the
coordinator's UDP broadcast path, and normally does not traverse routers.

### Alternative: Python UDP packet

On the Pi, Python 3 can send the same kind of UDP broadcast without a WOL
library. Edit the three example values before running; this sends a real
packet:

```bash
python3 - <<'PY'
import socket

mac = "aa:bb:cc:dd:ee:ff"
broadcast = "192.168.50.255"
port = 9

mac_bytes = bytes.fromhex(mac.replace(":", "").replace("-", ""))
if len(mac_bytes) != 6:
    raise ValueError("MAC address must contain exactly six bytes")
packet = b"\xff" * 6 + mac_bytes * 16
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
    sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sender.sendto(packet, (broadcast, port))
print("Magic packet sent; check whether the target boots.")
PY
```

## 4. If the target does not wake

- Recheck the target MAC, wired NIC, BIOS/UEFI setting, standby power and the
  NIC's `Wake-on: g` setting. Verify the supported shutdown state.
- Confirm the Pi's network, broadcast address, UDP port and firewall/routing
  rules. An IP address assigned to a bridge does not by itself identify the
  WOL NIC.
- Try a packet from the same network segment to distinguish a target issue
  from a routing issue. A successful test from another sender does **not**
  validate the Pi's route.
- If the machine powers on but does not become reachable, investigate its
  boot, network and cluster health separately. WOL is only the wake signal.
