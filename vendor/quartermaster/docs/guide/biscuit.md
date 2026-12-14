# Biscuit node

[Back to the guide](README.md)

Biscuit node mode makes Quartermaster a **6 GHz node** for a Biscuit, Biscuit Pro or Biscuit Ultra from [BiscuitShop](https://biscuitshop.us). The Biscuit runs the wardrive and logs everything with its own GPS. Quartermaster adds the 6 GHz band, which most Biscuits cannot hear.

It is in the **Node** menu: press **N** on the menu, or open **Node**, the last tile, with the Biscuit Shop and JCMK logos. Then choose **Biscuit node**. While the node runs, the line under the tile and the line beside **Biscuit node** say what it is doing, such as **Scanning**. The same menu has [JCMK node](jcmk.md), your own [nodes](nodes.md) and the node flasher.

<p align="center">
  <img src="../screens/node-menu.png" width="320" alt="The Node menu: My nodes, Flash a node, Biscuit node and JCMK node">
  <img src="../screens/biscuit.png" width="320" alt="The Biscuit Node screen before the node is started: what to do, and what the node reports as">
</p>

In node mode Quartermaster works exactly like the Biscuit Pager node for the Hak5 Pager by GSHD and [CodeHedge](https://github.com/CodeHedge), so the Biscuit treats every Quartermaster the same way:

- It reports to the Biscuit as a Pager node (`Pager:v1.1.0`) and sends only what the Pager node sends. It says `Pager:v1.1.0` again when the Biscuit adds it, gives it a job or answers it again, and every 30 seconds, so the Biscuit always shows it as a Pager.
- The Biscuit finds it and pairs with it from a node search, as it does the Pager.
- It scans **6 GHz only**. Once a second it goes back to 2.4 GHz channel 6 for a moment to talk to the Biscuit, and a network it hears there is never sent.
- The Hak5 Pager version of Quartermaster has the same mode on its **Biscuit** tile.

## What you need

- A **6 GHz USB Wi-Fi adapter**: a Wi-Fi 6E adapter with an MT7921AU or MT7925U chip, such as the ALFA AWUS036AXM. The built-in Wi-Fi has no 6 GHz. See [Wi-Fi adapters](wifi-adapters.md).
- A Wi-Fi country that allows 6 GHz. In most countries it does.
- The Biscuit set to **Extended** node mode. Secure node mode does not take Pager nodes. The Biscuit also needs firmware v1.7.0 or newer, the release that added Pager nodes.
- Deep scan's radio helper, which comes with Quartermaster. Node mode uses it even when Deep scan is off.

## Add it to your Biscuit

As with the Pager node, pairing is done on the Biscuit, not on Quartermaster.

1. Plug in the 6 GHz adapter and turn on the Biscuit in Extended node mode.
2. Press **N** on the menu, choose **Biscuit node** and press **OK** to open it. Press **OK** again to start. The screen says **Waiting**.
3. In the Biscuit manager app, search for nodes. Quartermaster shows up as a Pager node. Add it.
4. The screen says **Joined** and names the Biscuit.

## Use node mode

1. Open **Node > Biscuit node** and press **OK** to start, if it is not running yet.
2. Start a wardrive on the Biscuit. The screen says **Scanning** and counts:
   - **6 GHz heard**: networks the adapter heard on 6 GHz.
   - **Sent**: networks sent to the Biscuit.
   - **Updates**: every send, counting a network again each time it is sent, at most every 5 seconds.
   - **Waiting**: networks waiting for the next moment on channel 6.
3. **Esc** goes back. Node mode keeps running, and the menu shows its state under the **Node** tile.
4. Press **OK** on the Biscuit Node screen to stop. The adapter goes back to normal.

<p align="center">
  <img src="../screens/biscuit-node.png" width="320" alt="The Biscuit Node screen while it scans 6 GHz for a Biscuit Pro: 148 networks heard and 131 sent">
</p>

While node mode runs, a wardrive and Recon wait: node mode scans 6 GHz and nothing else. Stop it first. Only one node mode runs at a time, so stop [JCMK node](jcmk.md) mode before you start this one.

| The screen says | What to do |
| --- | --- |
| Waiting | Search for nodes in the Biscuit manager app and add this one. The Biscuit must be on, in Extended node mode. |
| Joined | Start a wardrive on the Biscuit. |
| Secure mode | Set the Biscuit to Extended node mode. |
| Old firmware | This Biscuit's firmware takes no 6 GHz nodes. Update it to v1.7.0 or newer. |
| Plug in a 6 GHz USB adapter | No USB adapter is plugged in. |
| No 6 GHz channels on the USB adapter | The adapter has no Wi-Fi 6E chip, or the Wi-Fi country allows no 6 GHz. |
| Node mode needs a 6 GHz adapter with an MT7921AU or MT7925U chip | The adapter has 6 GHz, but node mode works only with these two chips, such as the ALFA AWUS036AXM. |
| The 6 GHz adapter has no monitor mode | The adapter's driver gives no monitor mode, so it cannot hear or send node messages. |
| Node mode talks on 2.4 GHz channel 6, and the 6 GHz adapter does not have it | The Wi-Fi country leaves out channel 6. |
| The 6 GHz adapter is in use for a network | Disconnect the adapter from the network first. |
| The 6 GHz adapter went away. Plug it back in and press OK to start again. | The adapter was pulled out or lost power while node mode ran. Plug it back in and press **OK**. |
| The radio helper is still the last version. Try again in a minute. | You updated Quartermaster a moment ago and chose the longer name. The helper of the older version is still running, and it closes by itself. Wait a minute and press **OK** again. |

## The name on the Biscuit

Quartermaster tells the Biscuit that it is a Pager node, with the words `Pager:v1.1.0`. That is the name the Biscuit knows, and the one that has been tested with a Biscuit.

You can add QUARTERMASTER after it. The node then reports as `Pager:v1.1.0 QUARTERMASTER`.

On the Biscuit Node screen, while the node is off, press **N**. The line at the bottom shows what the node reports as. **N** again takes QUARTERMASTER off. Before version 1.4.10 this was also a setting, **Settings > Name on the Biscuit**. Your choice is kept.

The name cannot be changed while the node runs. Stop the node first. While it runs, the screen shows the name that is really being sent.

The Biscuit decides how it lists a node, and its firmware is not open source. So **Pager** stays the name a new install uses. If your Biscuit does not find Quartermaster with the longer name, or does not list it as a Pager, go back to **Pager**. Quartermaster itself scans and sends in the same way with either name.

## Credits

Biscuit node mode follows the [Pineapple Pager node for Biscuit](https://github.com/hak5/wifipineapplepager-payloads/pull/396) by GSHD and [CodeHedge](https://github.com/CodeHedge), the payload that makes a Hak5 Pager a 6 GHz node of a Biscuit. Quartermaster says to the Biscuit what that Pager node says, so the Biscuit takes it the same way. No code was copied from it. The Biscuit and the Biscuit Shop logo on the Node tile belong to [BiscuitShop](https://biscuitshop.us). See all [credits](license.md).

## On a DIY Raspberry Pi

Node mode works the same way on a Pi with a 6 GHz USB adapter. Choose **Node**, the last item of the menu, then **Biscuit node**. It has its own layout on both HATs. **OK** starts and stops it, and **K2** goes back. While the node is off, hold **K3** and choose **Name** to add QUARTERMASTER to the name, or to take it off.

The square screens show one column. While the node waits for the Biscuit, the screen says what to do next. Once it has joined, it names the Biscuit, and while it scans it shows the counts and the 6 GHz channel. The 1.44inch screen has room for seven short lines, so a line that does not fit whole is left out. The 1.3inch screen also says what the node reports as.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/biscuit.png" width="256" alt="Biscuit Node on the 1.44inch HAT before the node is started: what to do, with the Biscuit Shop logo"> | <img src="../screens/diy/240/biscuit.png" width="240" alt="Biscuit Node on the 1.3inch HAT before the node is started: what to do, and what the node reports as"> |
| <img src="../screens/diy/128/biscuit-node.png" width="256" alt="Biscuit Node on the 1.44inch HAT while it scans: 148 networks heard on 6 GHz, 131 sent and 17 waiting"> | <img src="../screens/diy/240/biscuit-node.png" width="240" alt="Biscuit Node on the 1.3inch HAT while it scans: 148 networks heard on 6 GHz, 131 sent and 17 waiting"> |
