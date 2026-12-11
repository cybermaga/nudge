#!/usr/bin/env bash
# FlightMode Study Lab - Distil Labs workflow with a mandatory --dry-run price gate before every billed step.
#
#   upload seed (free) -> synthetic TEST set -> teacher evaluation -> synthetic TRAIN set -> SLM training -> download
#
# Usage:  bash distil_pipeline/run_distil_workflow.sh            (interactive, asks before every billed job)
#         bash distil_pipeline/run_distil_workflow.sh --plan     (prints the plan, starts nothing)
# Every created ID is appended to distil_pipeline/runs/run.md. Never resubmit a billed job listed there;
# re-run a single step with the IDs from the ledger instead.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
DISTIL="${DISTIL_BIN:-$(command -v distil || echo "$HOME/.local/bin/distil")}"
PY="$ROOT/.venv/bin/python"
SEED="$HERE/dataset_seed"
RUNS="$HERE/runs"
LEDGER="$RUNS/run.md"
DASH="https://app.distillabs.ai"

if [[ "${1:-}" == "--plan" ]]; then
  cat <<'EOF'
Plan (nothing is started by --plan):
  0. local validation of dataset_seed (free)
  1. distil dataset create --data dataset_seed                      (free upload, empty splits)
  2. distil dataset generate-synthetic-data-test  <D0>  (dry-run, then confirm)  -> D1 with ~48 test rows
  3. distil teacher-evaluation create-from-dataset <D1> (dry-run, then confirm)  -> teacher score = ceiling
  4. distil dataset generate-synthetic-data-train <D1> (dry-run, then confirm)  -> D2 with ~256 train rows
  5. distil slm create-from-dataset <D2>              (dry-run, then confirm)  -> trained Qwen3.5-4B LoRA
  6. distil slm download --destination runs/<slm-id> <slm-id>      (free)    -> model.tar (model-adapter/)
Inspect the generated rows (distil dataset download) between steps 2 and 3 and between 4 and 5.
EOF
  exit 0
fi

json_get() { "$PY" -c 'import json,sys; d=json.load(sys.stdin); v=d
for k in sys.argv[1].split("."): v=v.get(k) if isinstance(v,dict) else None
print("" if v is None else v)' "$1"; }

log() { echo "$(date -u +%Y-%m-%dT%H:%MZ) | $*" | tee -a "$LEDGER"; }

confirm() {
  local answer
  read -r -p "$1 Type 'yes' to submit: " answer
  [[ "$answer" == "yes" ]] || { echo "Not confirmed. Stopping; nothing was submitted."; exit 3; }
}

# Price the exact submission with --dry-run, show it, and require an explicit 'yes'.
gate() {
  local label="$1"; shift
  local out price sufficient
  out="$("$DISTIL" "$@" --dry-run --output json)" || { echo "dry-run failed for $label"; exit 1; }
  price="$(printf '%s' "$out" | json_get price.label)"
  sufficient="$(printf '%s' "$out" | json_get sufficient_balance)"
  echo "[$label] dry-run price: ${price:-unknown}   balance: $(printf '%s' "$out" | json_get balance.label)   sufficient: $sufficient"
  [[ "$sufficient" == "True" || "$sufficient" == "true" ]] || { echo "Balance does not cover $label. Add funds at $DASH/billing"; exit 4; }
  confirm "[$label] costs ${price:-unknown}."
  log "$label approved at ${price:-unknown}"
}

submit() {  # prints the new entity id; fails on a non-zero exit or a missing id
  local out id
  out="$("$DISTIL" "$@" --output json)" || { echo "submission failed: $out" >&2; exit 1; }
  id="$(printf '%s' "$out" | json_get id)"
  [[ -n "$id" ]] || { echo "no id in response: $out" >&2; exit 1; }
  printf '%s' "$id"
}

wait_job() {  # group id
  local group="$1" id="$2" status
  echo "Waiting for $group $id (Ctrl-C is safe: the job keeps running; resume with the ledger IDs)"
  while true; do
    status="$("$DISTIL" "$group" status --output json "$id" 2>/dev/null | json_get status || true)"
    case "$status" in
      JOB_SUCCESS) log "$group $id JOB_SUCCESS"; return 0 ;;
      JOB_FAILURE|JOB_STOPPED) log "$group $id $status"; "$DISTIL" "$group" logs --output json "$id" | json_get logs | tail -40; exit 1 ;;
      *) printf '.'; sleep 60 ;;
    esac
  done
}

mkdir -p "$RUNS"
[[ -f "$LEDGER" ]] || printf '# FlightMode Study Lab - Distil run ledger (never resubmit a billed job listed here)\n\n' > "$LEDGER"

# ---- Step 0: local checks (free) ----
[[ -x "$DISTIL" ]] || { echo "distil CLI not found at $DISTIL"; exit 1; }
if "$DISTIL" whoami 2>&1 | grep -qi "not logged in"; then
  echo "Not signed in. Run:  $DISTIL auth   (then re-run this script)"; exit 2
fi
"$PY" "$HERE/validate_dataset_seed.py"
echo "Balance: $("$DISTIL" billing balance --output json | json_get balance.label)"

# ---- Step 1: upload seed (free) ----
D0="$(submit dataset create --data "$SEED")"
log "D0 seed dataset (free upload): $D0  $DASH/datasets/$D0"

# ---- Step 2: synthetic test set ----
gate "synthetic TEST set (target 48)" dataset generate-synthetic-data-test "$D0"
D1="$(submit dataset generate-synthetic-data-test "$D0")"
log "D1 synthetic test set: $D1  $DASH/datasets/$D1"
wait_job dataset "$D1"
echo "Inspect before paying for the teacher evaluation:  $DISTIL dataset download -d $RUNS/D1 $D1"
confirm "Have you reviewed the generated test rows?"

# ---- Step 3: teacher evaluation ----
gate "teacher evaluation" teacher-evaluation create-from-dataset "$D1"
TE="$(submit teacher-evaluation create-from-dataset "$D1")"
log "TE teacher evaluation: $TE  $DASH/teacher-evaluations/$TE"
wait_job teacher-evaluation "$TE"
"$DISTIL" teacher-evaluation metrics --output json "$TE" | tee -a "$LEDGER"
confirm "Is the teacher score good enough to distil from?"

# ---- Step 4: synthetic train set ----
gate "synthetic TRAIN set (target 256)" dataset generate-synthetic-data-train "$D1"
D2="$(submit dataset generate-synthetic-data-train "$D1")"
log "D2 synthetic train set: $D2  $DASH/datasets/$D2"
wait_job dataset "$D2"
echo "Inspect before paying for training:  $DISTIL dataset download -d $RUNS/D2 $D2"
confirm "Have you reviewed the generated train rows?"

# ---- Step 5: SLM training ----
gate "SLM training Qwen3.5-4B" slm create-from-dataset "$D2"
SLM="$(submit slm create-from-dataset "$D2")"
log "SLM training: $SLM  $DASH/slms/$SLM"
wait_job slm "$SLM"
"$DISTIL" slm metrics --output json "$SLM" | tee -a "$LEDGER"

# ---- Step 6: download (free) ----
DEST="$RUNS/$SLM"
"$DISTIL" slm download --destination "$DEST" "$SLM"
tar -xf "$DEST/model.tar" -C "$DEST"
log "downloaded model.tar to $DEST (model-adapter/, model_client.py)"
echo "Next: distil_pipeline/convert_adapter_to_gguf.md"
