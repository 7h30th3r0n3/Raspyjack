# Getting the most networks

[Back to the guide](README.md)

## The basics first

These matter more than anything else:

- **A good GPS fix.** Nothing is logged without one. See [First start and the GPS](first-start.md).
- **Adapters that work.** Check the Hardware screen (**H**) for amber lines before you drive.
- **Enough power.** Adapters that brown out miss networks. See [Power and USB hubs](power.md).
- **Settings that keep everything.** Leave **Wi-Fi bands kept** on **All**, **Weakest signal kept** on **Everything**, **Pause between sweeps** on **None** and **Hidden networks** on **Log**. These are the defaults.

**Rows per device** does not change how many networks you find. **Full track** only adds more rows for the same networks.

## How the bands are shared

- **Ordinary adapters** sweep their supported bands. With two tri-band USB adapters on Auto and Monitor Off, both retain 2.4, 5 and 6 GHz coverage where the driver and country settings allow it. Neither is automatically restricted to the higher bands. The built-in radio keeps its existing 2.4 GHz and internet responsibilities. You can deliberately select a narrower supported band set for an eligible USB adapter. See [Auto and explicit radio choices](wifi-adapters.md#automatic-wi-fi-and-radio-choices).
- **Nodes** split the channels between them, so with more nodes each channel is heard more often. See [Nodes](nodes.md).
- **Listening adapters** (Deep scan) also split the channels between them, each on its own share.
- **Wi-Fi bands kept** only leaves networks out of the log. It never finds more.

For 6 GHz you need a Wi-Fi 6E adapter (MT7921AU or MT7925U). See [Wi-Fi adapters](wifi-adapters.md#6-ghz).

## How fast an adapter scans

A scan request is limited by the adapter's enabled channels. Its duration depends on the driver,
firmware, regulatory settings and connection state. From 1.5.12, Channel priority **Auto** gives
eligible participants exact shares and requests full sweeps of those shares. The built-in radio and
independent fallback paths retain their ordinary scan requests. With **Pause between sweeps** set to
**None**, Quartermaster adds no configured pause between successful scans:

- **The next sweep is asked for promptly.** Where kernel scan events are available, Quartermaster reads the results after observing completion and asks for the next sweep. It keeps a 1.6-second minimum request gap, measured from the previous sweep's start, to avoid NetworkManager deferring a request that arrives too soon. A USB sweep that already takes several seconds normally needs no additional wait for this gap.
- **Long sweeps are read as they go.** A sweep over three bands can take several seconds. Every 2 seconds Quartermaster reads what the adapter has heard so far, so a network reaches the screen and the alerts within about 2 seconds of being heard.
- **Recent results are retained.** Each read considers observations since the previous read, with a recent-history window of up to 25 seconds during normal operation. GPS availability, configured filters, duplicate suppression and the driver's cache still determine which observations can be logged.
- **It falls back by itself.** Where Quartermaster cannot hear from Linux when a sweep ends, it reads the results once a second until no new ones arrive, as older versions always did.

NetworkManager can schedule a connected adapter differently because it must also maintain its connection.
The built-in Wi-Fi keeps that responsibility when it provides internet access. Measure its actual scan
rate rather than assuming the same timing as a disconnected USB adapter.

All three [Channel priority choices](channel-priority.md) use the same shared allocation. Auto scans
full assigned shares. Popular + full sweeps adds learned-channel revisits within each eligible USB
share; Full + popular (2 USB) gives one stable USB that visit pattern when at least two can participate.
A shorter priority sweep is not equivalent to a faster full assigned sweep, and rare-channel networks
can be delayed or missed while moving. Compare coverage and unique-network yield across the schedules.

**Pause between sweeps** adds a rest after each sweep to save battery. [Power guard](power.md) spaces out the sweeps of an adapter only while USB power runs short. To hear each channel more often, add adapters or [nodes](nodes.md).

The completed-scan rate is a measurement, not a speed limit. For example, one completed scan every five
seconds is twelve scans per minute on that adapter. Two adapters can work concurrently on different
shares. Adding their rates does not mean they find twice as many unique networks: shares can differ in
size and reception, and handoff or independent receivers can overlap. Country settings,
driver behavior, connected-network traffic and the number of enabled channels can affect the rate.

Wardrive temporarily [pauses saved-network auto-connect](wifi-adapters.md#automatic-connections-during-a-wardrive)
on eligible disconnected USB scanners. Avoiding a connection attempt can prevent an interruption, but it
does not shorten a radio's channel dwell or guarantee a faster sweep. Ordinary NetworkManager requests
retain their empty options on built-in and ordinary fallback paths. Eligible shared USB workers use
owned requests for their assigned frequencies. An explicit adapter band selection constrains that
assignment without shortening dwell. Completion notifications remove a polling delay, and a persistent
D-Bus connection avoids starting a new request process each time. Neither bypasses the driver's scan
schedule. Compare saved **Performance** reports for sweep counts, mean duration,
scan errors and GPS gaps under similar conditions; a higher scan count alone is not proof of better coverage.

The sweep counter records completed calls through the scanning backend. A fallback cache read after a
timeout can complete a call too. The counter does not certify that every physical channel was visited or
that every nearby network was heard.

The goal is more useful coverage per unit of time, not a larger counter. Reducing the number of scanned
channels or listening too briefly can increase the apparent rate while missing networks. Auto does not
supply a popular-channel-only list or restrict a tri-band USB to its higher bands. An explicit subset
keeps the enabled frequencies in the selected bands, including non-preferred 6 GHz channels, but excludes
networks on the other bands from that adapter. Comparing network yield requires a comparable route, time,
antenna setup and GPS availability. No scan-rate number
is a guaranteed maximum or a guarantee of outperforming another receiver.

To see how fast the adapters of your own device sweep, the repository has a tool. Stop the wardrive, then run it on the device, in a copy of the repository:

```sh
python3 tools/scan_probe.py
```

With two USB adapters it takes about a quarter of an hour. It prints numbers only, never a network name or an address, and it changes no setting. The report is also saved in `/tmp/qm-scan-probe.txt`. It says how often each adapter sweeps, how many networks the old and the new way of scanning hear, how soon a network is handed on after it was heard, and whether USB power ran short or a radio stopped answering during the run.

## Options that can help

They are under **Settings > Deep scan**. Deep scan, Direct scans and Radio tuning are **Off** by default. All adapters listen is on **Auto** by default, but it only does something once Deep scan is on. They need the [radio helper](deep-scan.md#the-radio-helper) that the install adds, and one restart after the first install.

### Deep scan

A spare USB adapter stops normal scanning and listens to all Wi-Fi traffic instead. Every network it hears goes into the log like any other. It also hears Flock cameras that only send short "probe" messages and never show a network of their own. It never sends anything. See [Deep scan](deep-scan.md).

### All adapters listen

With two or more USB adapters that can listen, **Auto** keeps the fewest adapters on normal scans that still cover every band, and every other USB adapter listens on its own share of the channels. **Off** keeps only one listening adapter.

### Direct scans

USB adapters start their own scans through the radio helper instead of through NetworkManager (the program that manages Wi-Fi connections). The results are fresher.

### Radio tuning

During a wardrive, eligible USB adapters can have power saving disabled and their transmit-power limit set to what Linux permits. Power saving can make an adapter doze between scans. With shared scans, the same scan owner applies tuning and records the previous power-save state. Cleanup restores that state and returns transmit-power policy to automatic; it cannot reconstruct an unknown previous manual transmit-power policy. Tuning that cannot be applied or safely restored is reported instead of being treated as successful. The install also keeps some devices from going to sleep while they are plugged in: the 7 adapters that can listen, u-blox GPS receivers and nodes on the ESP32's own USB port. See [the radio helper](deep-scan.md#the-radio-helper).

## Legal limits

- Quartermaster **never changes the regulatory domain**, the country setting Linux uses to decide which channels and how much power are allowed. Radio tuning only goes up to the limit that Linux reports for that country. **Settings > Country** sets the channels the nodes use, the LoRa cap's band and the channels Deep scan listens on (only those the adapter allows). It never changes the regulatory domain.
- Deep scan only listens and never sends a frame.
- 6 GHz in the United States is listen-only, and Linux enforces that.
- Quartermaster never joins a network by itself and never pairs with a device. Only **Settings > Home Wi-Fi** joins a network, the one you choose, and never during a wardrive.
- Record only what is legal where you are.

## An honest note

Deep scan, All adapters listen, Direct scans, Radio tuning and Power guard are designed and tested not to cost you networks:

- An adapter only listens when every one of its bands is still covered by normal scans (with a single listening adapter, nodes count for 2.4 and 5 GHz). 6 GHz is always kept by an adapter that scans normally.
- The only 6 GHz adapter always keeps scanning normally.
- If the processor gets too busy, listening adapters go back to normal scans one at a time.
- When power is fine, Power guard changes nothing.

Still, every street and every set of adapters is different. Whether an option finds **more** networks for you depends on your route and hardware. The only way to know is to compare.

## How to compare two drives

1. Pick a fixed route of 10 to 20 minutes and drive it four times, at about the same time of day.
2. Use the order **A, B, B, A**: lap 1 with the option off, laps 2 and 3 with it on, lap 4 off again. This evens out changes in traffic and time.
3. Start and stop a separate wardrive for each lap, so each lap has its own log.
4. Compare the number of Wi-Fi networks on each summary, band by band (2.4 / 5 / 6 GHz).

If you have a computer with Python, the repository has a tool that does the comparison for you. Copy the four `.wigle.csv` logs to the computer (see [Files and logs](files.md)) and run, in a copy of the repository:

```sh
python3 tools/deepscan_ab.py --a lap1.wigle.csv lap4.wigle.csv --b lap2.wigle.csv lap3.wigle.csv
```

For each band it prints how many unique networks each set found, how fast new ones came in, and how many of A's networks B found too. It passes only when B finds at least as many networks as A on every band.

## On a DIY Raspberry Pi

- **The built-in Wi-Fi** of a 3B+ or 4B sweeps 2.4 and 5 GHz. On a Zero W, Zero 2 W or 3B it sweeps 2.4 GHz only. See [Wi-Fi adapters](wifi-adapters.md#on-a-diy-raspberry-pi).
- **Set the Pi's own Wi-Fi country.** Quartermaster never changes it, on a Pi either. A ready SD card image does not set one. Until you set it, Wi-Fi keeps to the channels that are allowed everywhere, which leaves out 6 GHz and a few other channels. Set it on the **Localisation** page of Raspberry Pi Imager, or log in and run `sudo raspi-config nonint do_wifi_country US` with your own two-letter country code in place of `US`.
- **Settings > Country** sets the channels the nodes use and the channels Deep scan listens on, as on the CardputerZero. A Pi has no LoRa band to set.
- **Sweeps follow one another as closely as NetworkManager allows** on a Pi too, as [How fast an adapter scans](#how-fast-an-adapter-scans) says. A Pi whose built-in Wi-Fi is connected to your network sweeps with it about every 8 seconds.
- **The options that can help** need the radio helper. The Pi package and the ready images have it. See [Deep scan](deep-scan.md#on-a-diy-raspberry-pi).
- **To compare two drives,** copy the logs off the Pi as [Files and logs](files.md#on-a-diy-raspberry-pi) shows.
