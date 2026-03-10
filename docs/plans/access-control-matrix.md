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

## Query

| Operation | Anonymous | Logged-in (non-member) | Member | Creator | Admin |
|---|:---:|:---:|:---:|:---:|:---:|
| **Query core library** | yes | yes | yes | yes | yes |
| **Query a project** | — | — | yes | yes | yes (any) |

---

**"—"** = blocked (401 if not logged in, 403 if logged in but lacking the role)
