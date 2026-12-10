# CHiPS department workspace

Open **Departments** from the CHiPS admin sidebar. Navigation stays visible while
one section is shown at a time:

- **Overview**: totals for departments, allocated/used storage, files, ready files
  and accounts; free disk information; selected department status and shortcuts.
- **Departments**: search by name/short name, filter by status, and open a row's
  Files or Accounts directly. Click its name for its overview. Storage changes,
  enable/disable and deletion are under More; launcher visibility stays in its
  own column.
- **New department**: creation form and available server storage. After creating,
  the page opens Accounts with the new-account form expanded.
- **Files**: the selected department's uploads and processing status. Search by
  filename, filter by processing state, download, process/retry or delete files.
  Add files opens the upload area; processing help is available on demand.
- **Accounts**: the selected department's accounts. Search by username, filter by
  role, add accounts, block/unblock, change role, reset passwords or delete.

The department selector and chatbot link remain above the selected section.
Files and Accounts become available after selecting a department. Lists show ten
rows per page, with Previous/Next controls and counts. Table headers stay visible
inside their scroll area. Filters apply to the full loaded list before paging;
Process new files continues to apply to all new files in the department.

The URL fragment stores the selected section and department, so refresh and
browser Back/Forward can restore them. It stores no passwords, search text or
file contents. A department cannot be changed during an active upload batch.

## Implementation and rollout

- `public/departments.html`: section markup, persistent navigation and controls.
- `public/departments.css`: styles scoped to this page, using existing tokens.
- `public/departments.js`: navigation, selection, filtering and pagination, using
  the existing department APIs and request/upload helpers.
- `platform/public/assets/platform.js`: optional account display filtering and
  a render method; callers omitting that option retain their existing behavior.

These are static assets served by existing routes. After pulling `main` on the
app/GPU VM, reload the CHiPS Departments page with Ctrl+F5. CSS and script URLs on
this page have version tags. GAD/FG2 chat assets and backend/model configuration
are unchanged.
