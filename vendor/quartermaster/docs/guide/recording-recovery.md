# Recording durability and recovery

[Back to the guide](README.md)

Quartermaster **1.5.6** includes these improvements to save handling and the log-details screen. Radio settings
and recording formats keep their existing behavior. CardputerZero and Waveshare DIY have separate packages;
the DIY images remain prereleases while physical acceptance continues.

## When a save fails

Quartermaster writes a snapshot under a temporary name, flushes it, renames it and flushes its directory.
The directory step matters because it makes the new filename durable. A real storage error during that
step now reaches the existing recording warning. A filesystem that does not implement directory flushing
keeps its compatibility fallback; that fallback cannot provide the same durability guarantee.

The app continues collecting where file writes still work. A failed checkpoint is reported as incomplete,
and the final drive result keeps the history of failed writes even after storage recovers. Periodic aircraft
and mesh journal failures also reach the recording warning during the drive. Sound follows the existing
storage-warning setting.

A failed summary write retains its earlier `.summary.csv.part` fragments. A later successful save can use
those fragments. A completed save protects the observations included in it; observations after the last
successful checkpoint and failures inside the storage hardware remain outside that guarantee.

## After an interrupted drive

1. Open Quartermaster normally. Existing startup recovery runs before a new drive uses the log folder.
2. A valid committed aircraft or mesh journal is preferred. If it is missing or damaged, a complete
   `.json.part.tmp` journal can reconstruct the saved AIR/MESH file and its summary.
3. Recovered files appear in the ordinary **Logs** list and use the existing service eligibility rules.
4. A damaged or ambiguous source is retained under **`logs/.recovery/`**, using a unique name. An existing
   completed log is never overwritten. An unfinished compressed file or summary is retained for inspection
   rather than treated as a verified recording.

The recovery folder contains original recording data and may include locations and device identities.
It is private, is excluded from the upload list, and is not included in the shareable diagnostics export.
Retaining a file does not mean every byte in it can be recovered. If recovery reports an I/O error, keep
the original storage and logs available for inspection. Files are not automatically aged out or deleted
from `.recovery`; remove them only after deciding they are no longer needed.

## Large log details

Opening a saved log displays its filename and service results immediately. **Counting saved records…**
appears while a background worker reads the row and device totals. Back and other screen controls remain
available. Leaving the screen cancels further count work. Starting a wardrive or Recon also cancels it;
uncached counts wait until collection stops.

Counts use fixed 256 KiB chunks and a cache of at most 32 completed results. Changed files are counted again
when reopened. The numbers describe physical rows, as before; they do not imply service acceptance or
leaderboard credit. Upload eligibility remains a separate short read of the first record.
