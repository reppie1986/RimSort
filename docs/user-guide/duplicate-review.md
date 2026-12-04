---
title: Duplicate Review
layout: default
parent: User Guide
permalink: user-guide/duplicate-review
---

# Duplicate Review

## Duplicates in the normal list

Click **Duplicates** above the inactive list to show only mods with another
installed copy of the same package ID. No search text is required. The entries
stay in the normal list, with its usual selection, detail panel and actions.

Search and source filters can narrow that view further. The duplicate filter
survives sorting; turn it off to restore the normal view, or use reset all filters.
Singletons are hidden even in search-highlight mode. Selected matching entries
remain selected; excluded singletons are deselected. The active list is unchanged.

Shared package IDs identify copy candidates, not byte-identical content.

## Version mismatches in the normal list

Click **Version mismatches** beside **Duplicates** to show inactive copies that
RimSort flags for a game version mismatch. It uses the same version checks and
warning exemptions as the existing warnings, including soft warnings on 1.7.
A mismatch is a review candidate, not a verdict that the mod is broken.

Both toggles can be combined with search and source filters. Sorting preserves
the selection of filters; reset all filters clears both toggles. The active list
and actual installed files are unchanged.

## Preserve selected copies in Holding

Select inactive entries in the normal list, right-click and choose
**Move to Holding + unsubscribe…**. Only visible selected copies are included.
The **Holding** tab previews the exact sources and destinations before starting
a background batch. The default destination is **Rimworld Holding** beside the
Workshop `294100` directory; you can choose a separate folder.

Every selected directory is copied in full, including hidden files and empty
folders. Source and retained contents are checked by size and SHA-256 before
the batch removes a local original or requests a Workshop unsubscribe.
Existing Holding directories are never overwritten. Active copies, running
RimWorld processes, links and overlapping live mod roots are rejected.

Holding copies have their own storage-only catalogue. They are excluded from
normal lists, activation and dependency resolution. Their files and original
identity are preserved for reference. **Open selected folder** opens a copy
without installing it. A local copy carrying a Workshop ID remains a local
transfer; only copies under the configured Workshop root are unsubscribed.

Steam runs in a separate worker. A request is confirmed only when the item is
absent from both the subscription list and subscribed-state flag. Original
Workshop files may remain until Steam completes its cleanup. An unconfirmed
request is shown as unconfirmed, with the verified Holding copy retained.

Cancel stops pending work; submitted Steam requests may still complete. Batch
journals persist per instance in RimSort's data directory. Nothing resumes
automatically after restart. **Retry selected unsubscribe** explicitly retries
verified Workshop records after rechecking the retained files. Failed or
interrupted local moves show a recovery path in the details when applicable.
Closing RimSort waits for the worker to stop; it never discards retained copies.

## Optional review window

Open **View > Duplicate Review** to review existing Workshop and Local copies
without changing their files, subscriptions, active list or load priorities.
The existing duplicate-removal popup retains its behavior.

## Groups and priority

Copies are grouped by shared package IDs or Workshop IDs. **Grouped because**
shows the evidence. A matching name alone does not establish a duplicate, and
shared identities do not mean the file contents are identical.

**Easy**, **Compare** and **Investigate** provide deterministic queue ordering.
Easy identifies a two-copy Workshop/local group where only one copy declares
the target version. Invalid or conflicting identities require investigation.
These priorities do not choose a copy or certify compatibility or security.

Use name sorting in either direction, source toggles and search to narrow the
view. Groups with inactive copies are shown by default. Active counterparts
appear as context. Hidden matching copies remain listed in the details.

## Review choices

Select groups or their member rows and apply **Reviewed / resolved**,
**Keep both**, **Ignore duplicate for review** or **Needs investigation**.
Bulk review applies to the distinct groups selected.

**Prefer this copy** requires one explicit member. A preference records intent;
it does not activate that copy or alter how RimSort resolves duplicates.
**Hide resolved groups** hides reviewed groups except those needing investigation.

Choices and source/sort settings persist per instance in the fork profile.
Reviews reopen when group membership, active context or observed metadata
changes. Asset contents are not monitored or hashed by this view.

## Scope

The optional Duplicate Review window remains nondestructive. Holding transfers
are initiated separately from the normal inactive list. Replacement authoring,
comments and AI analysis remain outside these features.
