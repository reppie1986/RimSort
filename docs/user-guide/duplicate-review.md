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

This is milestone A1. Named browse-only directories are A2. Replacement
authoring, Holding transfers, unsubscribing, comments and AI analysis follow
separately. No new mutation controls are included in Duplicate Review.
