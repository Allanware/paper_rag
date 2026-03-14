# Access Control Matrix

## Roles

- **Anonymous** — not logged in
- **Logged-in** — valid account, but not a member of the project in question
- **Member** — added to a project by its creator or an admin
- **Creator** — the user who created the project (automatically a member)
- **Admin** — site-wide admin, seeded on startup

## Projects

| Operation | Anonymous | Logged-in (non-member) | Member | Creator | Admin |
|---|:---:|:---:|:---:|:---:|:---:|
| **See project exists** | — | — | own only | own only | all |
| **Create project** | — | yes (becomes creator) | yes | yes | yes |
| **Delete project** | — | — | — | yes | yes (any) |

## Members

| Operation | Anonymous | Logged-in (non-member) | Member | Creator | Admin |
|---|:---:|:---:|:---:|:---:|:---:|
| **View member list** | — | — | yes | yes | yes (any) |
| **Add member** | — | — | — | yes | yes (any) |
| **Remove member** | — | — | — | yes | yes (any) |

## Papers

| Operation | Anonymous | Logged-in (non-member) | Member | Creator | Admin |
|---|:---:|:---:|:---:|:---:|:---:|
| **Browse core papers** | yes (read-only) | yes | yes | yes | yes |
| **Browse project papers** | — | — | own projects | own projects | all |
| **Upload to core** | — | — | — | — | yes |
| **Upload to project** | — | — | yes | yes | yes (any) |
| **Delete core paper** | — | — | — | — | yes |
| **Delete project paper** | — | — | yes | yes | yes (any) |

### Paper scope model

- Papers are deduplicated globally by DOI. A DOI refers to one underlying paper record, not one copy per project.
- Core Library means the paper is visible to all projects.
- Project membership controls whether a user may attach an existing DOI to that project or upload a new DOI into that project.
- If a member uploads or adds by DOI into project `X` and that DOI already exists in project `Y`, the system shares the existing paper with project `X` instead of re-ingesting a second copy.
- Project membership does not imply exclusive ownership of a DOI. Privacy is enforced at query and listing time by project scope, not by preventing later attachment of the same DOI to another authorized project.

## Query

| Operation | Anonymous | Logged-in (non-member) | Member | Creator | Admin |
|---|:---:|:---:|:---:|:---:|:---:|
| **Query core library** | yes | yes | yes | yes | yes |
| **Query a project** | — | — | yes | yes | yes (any) |

---

**"—"** = blocked (401 if not logged in, 403 if logged in but lacking the role)
