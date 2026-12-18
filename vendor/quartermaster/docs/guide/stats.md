# Stats

[Back to the guide](README.md)

**Stats** shows your own numbers and ranks on WiGLE, WDGWars and Wardrift, on the Cardputer itself. It is new in 1.4.17, and its tile is on the menu where **Keys** was. **Keys** is now in **Settings**, the line above **About**. See [Uploads](uploads.md#where-keys-is).

Press **T** on the menu. The line under the tile says how many of the three sites are linked, such as "2 of 3 linked".

Stats has four pages. The first has all three sites. After it, each site has a full page of its own. The tabs at the top show which page you are on.

<p align="center">
  <img src="../screens/stats.png" width="320" alt="The first Stats page: WiGLE with 48,211 Wi-Fi networks, WDGWars with 39,174 found and Wardrift with 41,077 networks, each with how much it grew this week">
  <img src="../screens/stats-wigle.png" width="320" alt="The WiGLE page: 48,211 Wi-Fi networks, world rank 1,520 and month rank 88, this month against last month, and six more numbers">
</p>

| Key | What it does |
| --- | --- |
| **Z** and **C**, or the left and right arrows | The page before and the next page: ALL, WiGLE, WDGWars, Wardrift, and round again. |
| **F** and **X**, or the up and down arrows | On the first page: choose a site. |
| **OK** | On the first page: open the page of the chosen site. On the page of a site that is not linked yet: add its key, or sign in. |
| **R** | Ask the sites again. On the first page it asks all of them, on the page of a site only that one. |
| **D** | On the Wardrift page: sign out. After Wardrift ended the sign-in, **D** erases what is left of it. |
| **Esc** | Back to the menu. |

Stats needs the internet, as uploads do. Without it, the pages show the numbers they read last.

## Link your sites

Stats reads your numbers from each site with your own account.

- **WiGLE and WDGWars** answer with the keys you already use for uploads. If they are saved under **Settings > Keys**, there is nothing more to do. If not, open the page of the site and press **OK**. Keys opens on the right line. [Uploads](uploads.md#getting-your-keys) says where to find each key.
- **Wardrift** is different. Its upload key can send logs, but it cannot read stats. So the Wardrift page asks you to sign in with your Wardrift account, once.

To sign in to Wardrift:

1. Press **T** on the menu, then **Z** once. That is the Wardrift page.
2. Press **OK**. Type the name you sign in with at wardrift.net and press **OK**. The bar at the bottom says **OK Next**.
3. Type your password and press **OK**. The bar now says **OK Sign in**. The password shows as dots. The character you typed last shows for a moment, as on a phone, so you can catch a slip on the small keys.
4. The screen says "Signed in to Wardrift as blackbeard", with your own name, and the page fills with your numbers.

If Wardrift does not accept the name and password, press **OK** again. Your name is still in its box, so only the password is typed again.

<p align="center">
  <img src="../screens/stats-sign-in.png" width="320" alt="The Wardrift page before you sign in: it says that the upload key cannot read stats, with the button Press OK to sign in">
  <img src="../screens/stats-wardrift.png" width="320" alt="The Wardrift page: 41,077 networks, level 17 Ranger of the Technocracy, 640 exp to go to level 18, and six more numbers">
</p>

What happens to your password:

- It goes to wardrift.net over a secure connection, and nowhere else.
- It is never saved, not on the Cardputer and not in a log. Quartermaster keeps only the sign-in that Wardrift gives back, in a file that only your user can read. See [Files and logs](files.md#the-settings-folder).
- **D** on the Wardrift page signs out. It asks first. Then the sign-in and the saved Wardrift numbers are erased from the Cardputer.
- When Wardrift ends the sign-in, the page says "Wardrift ended the sign-in. Sign in again.", and the first page says "Sign in again". Press **OK** and sign in again. Your name is already filled in.
- If you do not want to sign in again, press **D**. The bar says **D Erase**. It asks first, then erases your Wardrift name and the saved Wardrift numbers from the Cardputer.
- When storage is full or broken, a sign-out cannot be written down, and the screen says "Storage problem. Wardrift is back after a restart". Free some space and sign out again.

Signing in changes nothing about uploads. Your logs still go to Wardrift with the upload key from **Settings > Keys**.

## The first page

Each site has a row with its logo, its name, who you are there and its main number:

| Site | Main number |
| --- | --- |
| WiGLE | **Wi-Fi networks**: the Wi-Fi networks you discovered with a GPS position. |
| WDGWars | **Total found**: your total on WDGWars. |
| Wardrift | **Networks**: the access points you discovered. |

Beside the name, a green **▲** shows how much the main number grew this week, such as "▲ 2,607 this week". Quartermaster works this out itself. It keeps one number for each day on which you open Stats. So the growth shows from the second day on, and it says "in 3 days" until there is a week of numbers. When you have not opened Stats for more than a week, the growth is the growth since then, with its own time, such as "▲ 2,211 in 21 days". Numbers that are themselves more than a week old show no growth, because it would not be the growth of now. On the first page, a long growth line is cut to the number alone, such as "▲ 123,456".

Choose a site with **F** and **X** and press **OK** to open its page. A site that has no numbers to show has a mark instead, such as **NO KEY**. See [The marks](#the-marks).

## The page of a site

On the left are the logo, the name of the site and who you are there, then the main number, how it grew, your ranks or groups, and one bar. On the right are six more numbers. The top right corner shows how old the numbers are, such as "just now" or "3 h ago", and a mark such as **LIVE**. When the numbers are saved ones, their age is followed by the reason, such as "3 h ago · no internet", as long as there is room for it. When the main number has not grown this week, the page says when it last did, such as "Last new find 3 days ago".

**WiGLE**

- **World** and **Month** are your ranks. "▲12" beside a rank means you moved up 12 places since the rank before. "▼" means you moved down.
- The bar **Month vs last** holds WiGLE's count for you this month against last month, such as "14 / 22".
- **Bluetooth** and **Cell towers** are the Bluetooth devices and cell towers you discovered.
- **This month** and **Last month** are the two numbers of the bar.
- **Sightings** is every Wi-Fi sighting WiGLE has from you. It is a large number, so it is written short, such as "402.1K".
- **All Wi-Fi** is every Wi-Fi network you discovered, with or without a GPS position.

**WDGWars**

- Under the main number are your gang, and your level or the number of your badges.
- The bar **New APs today** shows how many new access points WDGWars counted for you today, out of its limit for one day, such as "812 / 5,000". From 80 % of the limit the bar turns amber.
- **Wi-Fi**, **Bluetooth**, **Aircraft** and **Mesh nodes** are what you found of each kind.
- **Badges** and **Rank** are your badges and your place.

**Wardrift**

- Under the name are your character and your username, such as "Calico · blackbeard".
- Under the main number are your level with your class, and your faction.
- The bar **To level 18** shows how far you are to the next level, such as "640 exp to go".
- **Routes**, **Threats** and **Streak** are the routes you logged, the threats you flagged and how many days in a row you were out.
- **Level**, **Coin** and **To next level** are your level, your coin and the experience you still need.

A number that a site did not give shows as a dash. A number that is too long for its place is written short, such as "1.2M". One badge is "1 badge".

<p align="center">
  <img src="../screens/stats-wdgwars.png" width="320" alt="The WDGWars page: 39,174 found, the gang Night Owls, 3 badges, 812 of 5,000 new access points today, and six more numbers">
</p>

## How often the sites are asked

The sites are asked only while Stats is open. The menu, a wardrive and Recon ask nothing. A question that is on its way when you leave Stats still gets its answer, and the answer is kept for the next time.

- When you open Stats for the first time after a start, each linked site is asked, unless its numbers are less than 10 minutes old.
- While Stats stays open, WiGLE is asked again every 3 hours, and WDGWars and Wardrift every 30 minutes. WiGLE allows each account only a few questions a day, so it is asked less often.
- **R** asks at once, but each site at most once a minute. Sooner than that, the screen says "Just asked. Try again in a minute". After a try without internet nothing was sent, so **R** asks again after 5 seconds.
- When a site says it is busy, Quartermaster leaves it alone for 5 to 15 minutes, and **R** says how long to wait, such as "Try again in 14 min". After that time the site is asked again by itself. A page with nothing saved yet says so: "It is asked again in 15 min."
- While a sign-in to Wardrift is on its way, **R** says "Already signing in".
- After you change a key, the site is asked with the new key by itself, at most a minute after it was last asked. Until then its page says "Waiting to ask", or "Waiting" on a Pi.
- Without internet, a site is asked again after a minute.

## The marks

| Mark | What it means | What to do |
| --- | --- | --- |
| **LIVE** | The numbers came from the site the last time it was asked. | Nothing. |
| **READING** | The site is being asked now. | Wait a few seconds. |
| **SAVED** | The site could not be asked, so the page shows the numbers it gave last. Beside their age it says why: no internet, no answer or site error. | Check that the Cardputer is online, then press **R**. |
| **NO ANSWER** | The site gave no numbers, and none are saved yet. The page says what went wrong. | Check that the Cardputer is online, then press **R**. |
| **NO KEY** | There is no key for this site yet. | Open the page of the site, press **OK** and add the key. |
| **KEY REFUSED** | The site did not accept the key. | Press **OK** on the page of the site to open Keys, and check the key. For WiGLE, check both the API name and the API token. |
| **SIGN IN** | You are not signed in to Wardrift, or Wardrift ended the sign-in. | Press **OK** on the Wardrift page. |
| **SIGNING IN** | The sign-in is on its way to Wardrift. | Wait a few seconds. |

[Troubleshooting](troubleshooting.md#stats-messages) explains the messages Stats can show.

## The logos

The Wardrift logo comes with Quartermaster. The WiGLE logo is read from wigle.net and the WDGWars logo from wdgwars.pl, each the first time that site sends your stats, and they are then kept on the Cardputer. Until then, a badge with the first two letters of the site stands in, as in the pictures on this page. A site you have no key for is never asked, so it keeps its badge, and so does a site that is busy or does not accept your key. There is nothing to set up. A logo is read again after two weeks, so a site that changes its logo shows the new one.

Logos are read only while Stats is open, and only over a secure connection. A picture that could not be seen on the white plate, such as an empty one or a white mark on a clear ground, is left out, and so is one that is far too large. The lettered badge stays instead.

## On a DIY Raspberry Pi

**Stats** is in the menu list, between **Settings** and **Node**, where **Keys** was. The line under the list says how many sites are linked. The four pages have their own layout on both HATs.

- **The pages.** Move the joystick left and right to go through the four pages. The dots beside the title show which page you are on.
- **The first page.** Move up and down to choose a site, and press **OK** to open its page.
- **The page of a site.** The numbers are a list. Move up and down to scroll through it. The gold line at the right edge shows where you are in the list. When the numbers are saved ones, the list starts with the reason and with how old they are.
- **K3** offers **Refresh**, which is **R** on the CardputerZero. On the Wardrift page it also offers **Sign out**, which is **D**, or **Erase** after Wardrift ended the sign-in. **Pan details** shows the CardputerZero page at its real size. The bottom line of a page names **K3** whenever it has something to offer there.
- **K2** goes back to the menu.

**Linking a site.** On the page of a site without a key, **OK** opens **Keys** on the right line. On the Wardrift page, **OK** opens the box for your username, then the box for your password. Hold **K3** for the keyboard on the screen, or type on a USB keyboard. After a wrong password, your username is still in its box, so only the password is typed again. **Keys** itself is in **Settings**: open **Settings**, move the joystick up twice and press **OK**.

**The marks** are small words on a Pi: live, reading, saved, no answer, no key, refused, sign in and signing in. On its first page, the 1.44inch HAT has no room for the two longest, no answer and signing in. There the line under the name of the site says it. The page of a site always shows the mark.

**The logos** are kept on the Pi the same way. Stats needs the Pi to be online, as uploads do.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/stats.png" width="256" alt="Stats on the 1.44inch HAT, the first page: WiGLE with 48,211 Wi-Fi, WDGWars with 39,174 found and Wardrift with 41,077 networks"> | <img src="../screens/diy/240/stats.png" width="240" alt="Stats on the 1.3inch HAT, the first page: the three sites with their main numbers and how much each grew this week"> |
| <img src="../screens/diy/128/stats-wigle.png" width="256" alt="The WiGLE page on the 1.44inch HAT: 48,211 Wi-Fi networks, then the world rank, the month rank and this month against last month"> | <img src="../screens/diy/240/stats-wigle.png" width="240" alt="The WiGLE page on the 1.3inch HAT: 48,211 Wi-Fi networks, the ranks, this month against last month and the first three of the six numbers"> |
| <img src="../screens/diy/128/stats-wdgwars.png" width="256" alt="The WDGWars page on the 1.44inch HAT: 39,174 found, then the gang and the new access points of today"> | <img src="../screens/diy/240/stats-wdgwars.png" width="240" alt="The WDGWars page on the 1.3inch HAT: 39,174 found, the gang, the new access points of today and the first four of the six numbers"> |
| <img src="../screens/diy/128/stats-wardrift.png" width="256" alt="The Wardrift page on the 1.44inch HAT: 41,077 networks, then the class, the faction and 640 exp to go to level 18"> | <img src="../screens/diy/240/stats-wardrift.png" width="240" alt="The Wardrift page on the 1.3inch HAT: 41,077 networks, the class, the faction, the next level and the first three of the six numbers"> |
