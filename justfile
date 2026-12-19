# Kubernetes WireGuard Cluster - Ansible Automation
# Run 'just' or 'just help' to see available commands

# Default recipe - show help
default:
  @just help

# Show help menu
help:
  @echo "Kubernetes WireGuard Cluster - Ansible Automation"
  @echo ""
  @echo "Usage:"
  @echo "  just deploy [host]    - Deploy cluster to all hosts or only the specified host"
  @echo "  just deploy-regen     - Deploy with WireGuard key regeneration (all hosts)"
  @echo "  just dry-run [host]   - Preview WireGuard configuration changes (no actual changes)"
  @echo "  just reset            - Reset the entire cluster (WARNING: destructive)"
  @echo "  just clean <host>     - Clean CNI bridges on one worker"
  @echo "  just lint             - Validate all playbooks with ansible-lint"
  @echo "  just test             - Run Python tests for filter plugins"
  @echo ""
  @echo "Examples:"
  @echo "  just deploy           # Full cluster deployment with verification (all hosts)"
  @echo "  just deploy worker-1  # Deploy & verify only on host 'worker-1'"
  @echo "  just deploy-regen     # Deploy all hosts with regenerated WireGuard keys"
  @echo "  just dry-run          # Preview WireGuard config changes for all hosts"
  @echo "  just dry-run cm4      # Preview WireGuard config changes for cm4 only"
  @echo "  just reset            # Destroy everything and reset to clean state"
  @echo "  just clean cm4        # Clean CNI interfaces on cm4"
  @echo "  just lint             # Check playbook syntax"
  @echo "  just test             # Run filter plugin tests"

# Deploy the complete cluster (runs deployment + verification)
deploy host='':
  @bash -uc '\
    set -euo pipefail; \
    if [ -n "{{host}}" ]; then \
      echo "Deploying Kubernetes cluster with WireGuard... (limit: {{host}})"; \
      if [ "{{host}}" != "k8s" ] && [ "{{host}}" != "control_plane" ]; then \
        echo "ℹ️  Including control plane (required for worker node configs)"; \
        LIMIT=( -l "k8s,{{host}}" ); \
      else \
        LIMIT=( -l "{{host}}" ); \
      fi; \
    else \
      echo "Deploying Kubernetes cluster with WireGuard... (all hosts)"; \
      LIMIT=(); \
    fi; \
    uv run ansible-playbook -i inventory.yml "${LIMIT[@]}" site.yml; \
    echo "✅ Deployment phase complete, running verification..."; \
    uv run ansible-playbook -i inventory.yml "${LIMIT[@]}" verify.yml; \
    echo "✅ Cluster fully deployed and verified"; \
  '

# Deploy with WireGuard key regeneration (all hosts)
deploy-regen:
  @echo "⚠️  WARNING: This will regenerate all WireGuard keys on all hosts!"
  @echo "Deploying Kubernetes cluster with WireGuard key regeneration..."
  uv run ansible-playbook -i inventory.yml site.yml -e "wireguard_regenerate_keys=true"
  @echo "✅ Deployment phase complete, running verification..."
  uv run ansible-playbook -i inventory.yml verify.yml
  @echo "✅ Cluster fully deployed and verified with new WireGuard keys"

# Preview WireGuard configuration changes (dry-run mode)
dry-run host='':
  @bash -uc '\
    set -euo pipefail; \
    if [ -n "{{host}}" ]; then \
      echo "🔍 Previewing WireGuard configuration changes... (limit: {{host}})"; \
      if [ "{{host}}" != "k8s" ] && [ "{{host}}" != "control_plane" ]; then \
        echo "ℹ️  Including control plane (required for worker node configs)"; \
        LIMIT=( -l "k8s,{{host}}" ); \
      else \
        LIMIT=( -l "{{host}}" ); \
      fi; \
    else \
      echo "🔍 Previewing WireGuard configuration changes... (all hosts)"; \
      LIMIT=(); \
    fi; \
    uv run ansible-playbook -i inventory.yml "${LIMIT[@]}" site.yml --tags=wireguard -e "wireguard_dry_run=true"; \
    echo ""; \
    echo "✅ Dry-run complete - no changes were applied"; \
    echo "💡 To apply changes, run: just deploy {{host}}"; \
  '

# Reset the entire cluster (destructive!)
reset:
  #!/usr/bin/env bash
  echo "⚠️  WARNING: This will completely destroy the cluster!"
  read -p "Are you sure? Type 'yes' to continue: " confirm
  if [ "$confirm" = "yes" ]; then
    uv run ansible-playbook -i inventory.yml reset.yml
    echo "✅ Cluster reset complete"
  else
    echo "Cancelled"
    exit 1
  fi

# Clean up CNI interfaces and restart services
clean host:
  @echo "Cleaning CNI interfaces and restarting services..."
  uv run ansible-playbook -i inventory.yml maintenance.yml --tags=clean-cni --limit="{{host}}"
  @echo "✅ Cleanup complete"

# Run ansible-lint on playbooks
lint:
  @echo "Running ansible-lint on playbooks..."
  uv run ansible-lint
  @echo "✅ Lint check complete"

# Run Python tests for filter plugins
test:
  @echo "Running filter plugin tests..."
  uv run pytest tests/ -v
  @echo "✅ Tests passed"
