#!/usr/bin/env bash
set -euo pipefail

# ── Cloudflare Tunnel deployment for skala-lab-vault.org ──
# Run: bash deploy/setup.sh
# Requires: sudo access, browser for Cloudflare auth

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DEPLOY_DIR="$REPO_DIR/deploy"
ENV_FILE="$REPO_DIR/.env"
DOMAIN="skala-lab-vault.org"
TUNNEL_NAME="skalalab-vault"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m'

info()  { echo -e "${GREEN}[INFO]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; }
step()  { echo -e "\n${BOLD}── $* ──${NC}"; }

confirm() {
    read -rp "$1 [Y/n] " answer
    case "${answer:-Y}" in
        [Yy]*) return 0 ;;
        *) return 1 ;;
    esac
}

# ────────────────────────────────────────────────────────────
step "Pre-flight checks"
# ────────────────────────────────────────────────────────────

echo -e "
${BOLD}Before running this script, complete these steps in your browser:${NC}

  1. Sign up / log in at ${BOLD}https://dash.cloudflare.com${NC}
  2. 'Add a site' → enter ${BOLD}${DOMAIN}${NC} → select Free plan
  3. Cloudflare shows two nameservers — copy them
  4. In Namecheap → Domain List → ${DOMAIN} → Nameservers → Custom DNS
     → paste the two Cloudflare nameservers
  5. Back in Cloudflare, click 'Check nameservers' (propagation: 5-30 min)
  6. Cloudflare SSL/TLS → set encryption mode to ${BOLD}Full (strict)${NC}
"

if ! confirm "Have you completed the Cloudflare DNS setup above?"; then
    info "Complete the DNS setup first, then re-run this script."
    exit 0
fi

# ────────────────────────────────────────────────────────────
step "Step 1: Install cloudflared"
# ────────────────────────────────────────────────────────────

if command -v cloudflared &>/dev/null; then
    info "cloudflared already installed: $(cloudflared --version)"
else
    info "Downloading cloudflared .deb package..."
    ARCH=$(dpkg --print-architecture)  # amd64, arm64, etc.
    DEB_URL="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH}.deb"
    TMP_DEB=$(mktemp /tmp/cloudflared-XXXXXX.deb)
    curl -fsSL "$DEB_URL" -o "$TMP_DEB"
    sudo dpkg -i "$TMP_DEB"
    rm -f "$TMP_DEB"
    info "Installed: $(cloudflared --version)"
fi

# ────────────────────────────────────────────────────────────
step "Step 2: Authenticate with Cloudflare"
# ────────────────────────────────────────────────────────────

if [ -f "$HOME/.cloudflared/cert.pem" ]; then
    info "Already authenticated (cert.pem exists)."
else
    info "Opening browser for Cloudflare authentication..."
    info "Select the ${BOLD}${DOMAIN}${NC} zone when prompted."
    cloudflared tunnel login
fi

# ────────────────────────────────────────────────────────────
step "Step 3: Create tunnel"
# ────────────────────────────────────────────────────────────

# Check if tunnel already exists
EXISTING_ID=$(cloudflared tunnel list -o json 2>/dev/null \
    | python3 -c "import sys,json; tunnels=json.load(sys.stdin); print(next((t['id'] for t in tunnels if t['name']=='$TUNNEL_NAME'), ''))" 2>/dev/null || true)

if [ -n "$EXISTING_ID" ]; then
    TUNNEL_ID="$EXISTING_ID"
    info "Tunnel '${TUNNEL_NAME}' already exists: ${TUNNEL_ID}"
else
    info "Creating tunnel '${TUNNEL_NAME}'..."
    CREATE_OUTPUT=$(cloudflared tunnel create "$TUNNEL_NAME" 2>&1)
    echo "$CREATE_OUTPUT"
    TUNNEL_ID=$(echo "$CREATE_OUTPUT" | grep -oP '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -1)
    if [ -z "$TUNNEL_ID" ]; then
        error "Could not extract tunnel ID from output. Please check above."
        exit 1
    fi
    info "Tunnel created: ${TUNNEL_ID}"
fi

# ────────────────────────────────────────────────────────────
step "Step 4: Generate cloudflared config"
# ────────────────────────────────────────────────────────────

CREDS_FILE="$HOME/.cloudflared/${TUNNEL_ID}.json"
if [ ! -f "$CREDS_FILE" ]; then
    error "Credentials file not found: ${CREDS_FILE}"
    error "This usually means the tunnel was created on a different machine."
    exit 1
fi

cat > "$DEPLOY_DIR/cloudflared.yml" <<EOF
tunnel: ${TUNNEL_ID}
credentials-file: ${CREDS_FILE}

ingress:
  - hostname: ${DOMAIN}
    service: http://localhost:8001
  - hostname: www.${DOMAIN}
    service: http://localhost:8001
  # FLIM Playground public site, see ~/Documents/flim-playground-web
  - hostname: flim-playground.${DOMAIN}
    service: http://127.0.0.1:8601
  - service: http_status:404
EOF

info "Config written to deploy/cloudflared.yml"

# ────────────────────────────────────────────────────────────
step "Step 5: Route DNS"
# ────────────────────────────────────────────────────────────

info "Routing ${DOMAIN} → tunnel..."
cloudflared tunnel route dns "$TUNNEL_NAME" "$DOMAIN" || warn "DNS route for ${DOMAIN} may already exist (OK to continue)"

info "Routing www.${DOMAIN} → tunnel..."
cloudflared tunnel route dns "$TUNNEL_NAME" "www.${DOMAIN}" || warn "DNS route for www.${DOMAIN} may already exist (OK to continue)"

# ────────────────────────────────────────────────────────────
step "Step 6: Install and start cloudflared systemd service"
# ────────────────────────────────────────────────────────────

info "Installing cloudflared.service..."
sudo cp "$DEPLOY_DIR/cloudflared.service" /etc/systemd/system/cloudflared.service
sudo systemctl daemon-reload
sudo systemctl enable cloudflared
sudo systemctl restart cloudflared
info "cloudflared service started."

# ────────────────────────────────────────────────────────────
step "Step 7: Update .env ALLOWED_ORIGINS"
# ────────────────────────────────────────────────────────────

PROD_ORIGINS="https://${DOMAIN},https://www.${DOMAIN}"

if [ -f "$ENV_FILE" ]; then
    if grep -q "^ALLOWED_ORIGINS=" "$ENV_FILE"; then
        CURRENT=$(grep "^ALLOWED_ORIGINS=" "$ENV_FILE" | cut -d= -f2-)
        if echo "$CURRENT" | grep -q "https://${DOMAIN}"; then
            info "ALLOWED_ORIGINS already includes ${DOMAIN}"
        else
            # Append production origins to existing value
            NEW_ORIGINS="${CURRENT},${PROD_ORIGINS}"
            sed -i "s|^ALLOWED_ORIGINS=.*|ALLOWED_ORIGINS=${NEW_ORIGINS}|" "$ENV_FILE"
            info "Appended production origins to ALLOWED_ORIGINS"
        fi
    else
        echo "ALLOWED_ORIGINS=${PROD_ORIGINS}" >> "$ENV_FILE"
        info "Added ALLOWED_ORIGINS to .env"
    fi
else
    warn ".env not found — copy .env.example and configure it."
fi

# ────────────────────────────────────────────────────────────
step "Step 8: Rebuild frontend"
# ────────────────────────────────────────────────────────────

if confirm "Rebuild frontend now?"; then
    info "Building frontend..."
    cd "$REPO_DIR/frontend" && npm run build
    cd "$REPO_DIR"
    info "Frontend built."
else
    warn "Skipping frontend build. Run: cd frontend && npm run build"
fi

# ────────────────────────────────────────────────────────────
step "Step 9: Restart application"
# ────────────────────────────────────────────────────────────

info "Restarting skalalab-vault service..."
sudo systemctl restart skalalab-vault
info "Application restarted."

# ────────────────────────────────────────────────────────────
step "Deployment complete"
# ────────────────────────────────────────────────────────────

echo -e "
${GREEN}${BOLD}All done!${NC} Verify with:

  ${BOLD}systemctl status cloudflared${NC}
  ${BOLD}systemctl status skalalab-vault${NC}
  ${BOLD}curl -s https://${DOMAIN}/health${NC}

Then open ${BOLD}https://${DOMAIN}${NC} in your browser.

If DNS hasn't propagated yet, wait a few minutes and try again.
Tunnel logs: ${BOLD}journalctl -u cloudflared -f${NC}
App logs:    ${BOLD}journalctl -u skalalab-vault -f${NC}
"
