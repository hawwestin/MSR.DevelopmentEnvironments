# WOL magic packets
## Esential knowledge 
list ip on the host
```bash
ip -br -4 addr
```
Then use vmbr0 to get its mac
```bash
ip link show dev vmbr0
```
Then use the mac to send a WOL packet
```bash
echo -e "\x00\x00\x00\x00\x00\x00" | sudo etherwake -i vmbr0
```
## General knowledge
Wake-on-LAN (WOL) is a technology that allows a computer to be turned on remotely over a network using a special network packet, usually a Magic Packet.

Here is a detailed guide on how to send WOL to a PC:

### 1. Prerequisites (Must be done on the PC to be woken up)
WOL does not work unless certain settings are configured on the target PC:

*   **Hardware Support:** The network interface card (NIC) must support WOL. Most modern NICs do.
*   **BIOS/UEFI Configuration:** You must enable WOL settings in the computer's BIOS/UEFI (look for settings like "Wake on LAN," "Power Management," or "ACPI").
*   **Operating System Configuration:**
    *   **Windows:** In Device Manager, go to the network adapter properties -> Advanced tab, and ensure settings like "Wake on Magic Packet" or "Wake on LAN" are enabled. You may also need to configure the power plan to allow wake-up events.
    *   **Linux:** Use `ethtool` (`sudo ethtool <interface> wol g`) to verify and set the WOL mode to 'g' (magic packet).
        *   `ethtool enp2s0 | grep -i wake` 
        *   expected : `Supports Wake-on: pumbg`  g = wak up by MagicPacket . d = disabled 
*   **Network Configuration:** Ensure that the NIC's MAC address is correctly identified.

### 2. Sending the WOL Packet (From the remote machine)
To wake up the PC, you need to send a Magic Packet (a specific sequence of Ethernet frames containing the target PC's MAC address repeated 16 times) to the network broadcast address (usually `255.255.255.255` or the subnet broadcast).

Here are the most common methods:

#### A. Dedicated Software (Easiest)
*   **`WakeOnLan` (Windows/macOS):** Simple GUI tools that handle the packet construction and sending.
*   **`wakeonlan` (Linux/macOS):** A common command-line utility.
    ```bash
    # Example usage on Linux
    wakeonlan <Target_MAC_Address>
    ```

#### B. Python Script (Flexible)
If you prefer scripting, you can use Python with a library like `scapy` to construct and send the packet:
```python
from scapy.all import Ether, ARP, sendp

# Replace with the target MAC address
target_mac = "AA:BB:CC:DD:EE:FF"
# Broadcast MAC
broadcast_mac = "ff:ff:ff:ff:ff:ff"

# Create the Magic Packet (6 bytes of FF repeated 16 times)
magic_packet = Ether(src=None, dst=broadcast_mac) / Ether(src=None, dst=target_mac)
# Note: The Magic Packet is typically just the target MAC repeated 16 times.

# Sending it across the network
sendp(magic_packet, iface="<your_network_interface>")
print(f"Magic packet sent to {target_mac}")
```
*(Note: This requires `scapy` and elevated privileges.)*

#### C. Network Device/Server
If you are using a dedicated server (like a Raspberry Pi or a dedicated automation server), you can set up a small service (e.g., using `cron` or a simple web API) that executes the `wakeonlan` command when triggered.

### ⚠️ Important Considerations
1.  **MAC Address:** You **must** know the target PC's MAC address. You can find this using `ip a` (Linux) or `ipconfig /all` (Windows).
2.  **Network Segmentation:** If the remote machine and the target PC are on different subnets, the WOL packet must be forwarded by a router (usually by setting up specific port forwarding or allowing broadcast traffic across the subnet).
3.  **Firewalls:** Ensure local firewalls on the remote sending machine are not blocking the necessary outgoing traffic.

I recommend starting by ensuring the **prerequisites** are met on the target PC, and then using a simple utility like `wakeonlan` on the remote machine to test it.

