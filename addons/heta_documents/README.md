# HETA Documents

Install the addon with HETA Access available. Open Documents in the Odoo app menu.
A Settings administrator creates a top-level folder and chooses Share. New roots
are private to Settings administrators. No sample folders or public links are created.

## Sharing

Choose individual internal accounts, published HETA roles or all internal accounts
in the active company. Role membership follows applied grants linked to an active
employee and their current login. The highest applicable grant wins.

- Viewers can browse, download any revision and save personal favorites.
- Contributors can also add files and folders.
- Editors can also rename, tag, move files, upload revisions, trash and restore.
- Managers can also share folders and replace inherited permissions.

A custom share replaces all inherited grants. A separately shared folder appears
at Home when its parent is inaccessible. Trashing a folder hides its entire tree.
Only Settings administrators can move folders. Moving a file changes who can
access its full version history. Settings administrators can access every item
in their allowed companies.

## Operations

Files use Odoo binary attachments. Back up the database and filestore together.
Uploads are sequential, up to 25 MiB per file. Server request limits must allow
the base64 payload. Search covers visible names, owners and tags. Recent sorts
files by upload date. Trash and revisions are retained indefinitely. The explorer
loads all accessible metadata for one company, so benchmark before large imports.

Run the Odoo tests with --test-tags /heta_documents on a separate database with
Chrome and websocket-client available.
