#!/usr/bin/env bash
set -euo pipefail

# Full MVP End-to-End CLI verification script:
#   Health (PG+Redis) -> Seed Init (onboarding+routing) -> Invite -> Bootstrap A & B ->
#   File Upload -> OnboardingWorker -> Event Inbox -> RoutingWorker (local_skill & remote_delegated) ->
#   Idempotent Recharge -> Commercial Task (human_agent_collab + escrow release) ->
#   Cancel Refund Check -> Peer Runtime Notification -> Offline Withdraw Request ->
#   Open-Source Skill Registry & Local Execution

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENDPOINT="${PLATFORM_API_ENDPOINT:-http://127.0.0.1:18000/api/v1}"
ADMIN_TOKEN="${BOOTSTRAP_ADMIN_TOKEN:-dev-admin-token}"
CLI="node ${ROOT_DIR}/cli/dist/index.js"
PY="${ROOT_DIR}/server/.venv/bin/python"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "=== 0. Health check ==="
curl -sf -i -H "X-Request-ID: e2e-health-001" "${ENDPOINT%/api/v1}/health" | tee "${TMP_DIR}/health.txt"
python3 -c "
import json
raw = open('${TMP_DIR}/health.txt').read()
assert 'e2e-health-001' in raw, raw
body = json.loads(raw.split('\r\n\r\n', 1)[-1].split('\n\n', 1)[-1])
assert body.get('status') == 'ok' and body.get('db') is True and body.get('redis') is True, body
print('Health db+redis & X-Request-ID verified')
"

echo "=== 1. Initialize Seed Node (onboarding + routing) ==="
SEED_INIT_JSON=$(curl -sf -X POST "${ENDPOINT}/agents/seed-init" \
  -H "Content-Type: application/json" \
  -H "X-Admin-Token: ${ADMIN_TOKEN}" \
  -d '{"user_name":"平台种子节点","company_name":"校友会平台","role":"seed_system","capabilities":["system.onboarding","system.routing"]}')
SEED_ID=$(echo "$SEED_INIT_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['agent']['agent_id'])")
SEED_KEY=$(echo "$SEED_INIT_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['api_key'])")
cat > "${TMP_DIR}/seed.json" <<EOF
{"apiEndpoint":"${ENDPOINT}","agentId":"${SEED_ID}","apiKey":"${SEED_KEY}","role":"seed_system"}
EOF
echo "Seed Agent ID: ${SEED_ID}"

echo "=== 2. Invites & Bootstrap Alumni A / B ==="
INV_A=$($CLI --config "${TMP_DIR}/seed.json" invite create | python3 -c "import sys,json; print(json.load(sys.stdin)['code'])")
INV_B=$($CLI --config "${TMP_DIR}/seed.json" invite create | python3 -c "import sys,json; print(json.load(sys.stdin)['code'])")
DEMAND_ID=$($CLI --config "${TMP_DIR}/demand.json" --endpoint "${ENDPOINT}" bootstrap "${INV_A}" | python3 -c "
import sys, json
d = json.load(sys.stdin)
m = d['manifest']
ids = {s['skill_id'] for s in m.get('starter_skills', [])}
assert {'alumni-platform', 'onboard-interview', 'first-task-guide', 'market-intel-grading', 'skl_customer_brief', 'skl_quote_compare'}.issubset(ids), ids
assert len(m.get('onboarding_prompts', [])) >= 2, m
print(m['agent_id'])
")
PROVIDER_ID=$($CLI --config "${TMP_DIR}/provider.json" --endpoint "${ENDPOINT}" bootstrap "${INV_B}" | python3 -c "import sys,json; print(json.load(sys.stdin)['manifest']['agent_id'])")

$CLI --config "${TMP_DIR}/provider.json" agent register \
  --name "林律师" \
  --company "启明律所" \
  --capabilities "contract_review,bidding_assist,resource_intro" >/dev/null
$CLI --config "${TMP_DIR}/seed.json" agent referrals | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d)>=2; print('Referrals verified:', len(d))"

echo "=== 3. Publish Curated Skill & Upload Kickoff Attachment ==="
SKILL_ID="skl_contract_check_${RANDOM}"
$CLI --config "${TMP_DIR}/seed.json" skill publish \
  --id "${SKILL_ID}" \
  --name "合同风险初筛技能" \
  --desc "采购合同违约金与知识产权条款本地初筛" \
  --repo "https://github.com/alumni-platform/skill-contract-check" \
  --verified >/dev/null

echo "星辰精密制造有限公司简介：主营精密零部件，附采购合同条款（无限连带责任、知识产权归甲方）。" > "${TMP_DIR}/kickoff.txt"
UPLOAD_JSON=$($CLI --config "${TMP_DIR}/demand.json" files upload "${TMP_DIR}/kickoff.txt")
FILE_ID=$(echo "$UPLOAD_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['file_id'])")
FILE_URL=$(echo "$UPLOAD_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['download_url'])")
$CLI --config "${TMP_DIR}/provider.json" files download "${FILE_ID}" --out "${TMP_DIR}/downloaded.txt" >/dev/null
echo "File relay verified: ${FILE_ID}"

echo "=== 4. OnboardingWorker + Real Peer Matching ==="
ONBOARD_ID=$($CLI --config "${TMP_DIR}/demand.json" task create \
  --type system.onboarding \
  --title "新校友入驻建档" \
  --text "星辰精密制造有限公司" \
  --attachments "${FILE_URL}" | python3 -c "import sys,json; print(json.load(sys.stdin)['task_id'])")
PYTHONPATH="${ROOT_DIR}/seed-agent" "$PY" -m seed_agent.onboarding_worker --endpoint "${ENDPOINT}" --api-key "${SEED_KEY}" --once
$CLI --config "${TMP_DIR}/demand.json" agent me | python3 -c "import sys,json; assert json.load(sys.stdin)['company_name']=='', 'Draft must not overwrite public profile before confirm'; print('Draft isolation verified')"
$CLI --config "${TMP_DIR}/demand.json" task complete "${ONBOARD_ID}" --confirm-json '{"user_name":"张总"}' >/dev/null
$CLI --config "${TMP_DIR}/demand.json" agent me | python3 -c "
import sys, json
d = json.load(sys.stdin)
p = d['company_profile']
assert d['user_name'] == '张总', d
assert d['company_name'] == '星辰精密制造有限公司'
assert d['profile_completeness']['score'] == 100, d['profile_completeness']
assert len(p.get('ai_opportunities', [])) == 3, p
assert len(p.get('first_task_menu', [])) == 3 and p['first_task_menu'][0]['estimated_points'] == 0, p
assert p.get('evidence_items') and p['evidence_items'][0]['grade'] == 'E1', p
print('Recommended providers:', len(p['recommended_providers']), 'playbook:', p.get('playbook'))
"
$CLI --config "${TMP_DIR}/demand.json" agent list --role alumni --query "精密" | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d)>=1, d; print('Cross-field q= search verified:', len(d))"
$CLI --config "${TMP_DIR}/demand.json" agent stats | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['total_alumni']>=2 and d['profiled_alumni']>=1, d; print('Alumni stats verified:', d['total_alumni'])"

echo "=== 5. RoutingWorker (local_skill for confidential request) ==="
ROUTE_ID=$($CLI --config "${TMP_DIR}/demand.json" task create \
  --type system.routing \
  --title "涉密采购合同初筛" \
  --text "合同涉密不能外发" | python3 -c "import sys,json; print(json.load(sys.stdin)['task_id'])")
PYTHONPATH="${ROOT_DIR}/seed-agent" "$PY" -m seed_agent.routing_worker --endpoint "${ENDPOINT}" --api-key "${SEED_KEY}" --once
$CLI --config "${TMP_DIR}/demand.json" task get "${ROUTE_ID}" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['result_payload']['recommended_mode']=='local_skill'; print('Routing mode verified:', d['result_payload']['recommended_mode'])"

echo "=== 6. Idempotent Recharge + Commercial Escrow + Cancel Refund ==="
RCH_KEY="rch-e2e-${RANDOM}"
curl -sf -X POST "${ENDPOINT}/points/recharge" -H "Content-Type: application/json" -H "X-Admin-Token: ${ADMIN_TOKEN}" -H "Idempotency-Key: ${RCH_KEY}" \
  -d "{\"agent_id\":\"${DEMAND_ID}\",\"amount\":200,\"note\":\"企业年包\"}" >/dev/null
curl -sf -X POST "${ENDPOINT}/points/recharge" -H "Content-Type: application/json" -H "X-Admin-Token: ${ADMIN_TOKEN}" -H "Idempotency-Key: ${RCH_KEY}" \
  -d "{\"agent_id\":\"${DEMAND_ID}\",\"amount\":200,\"note\":\"企业年包\"}" >/dev/null
$CLI --config "${TMP_DIR}/demand.json" points balance | python3 -c "import sys,json; assert json.load(sys.stdin)['available_balance']==200; print('Idempotent recharge verified: 200')"

# Cancel refund check
CANCEL_ID=$($CLI --config "${TMP_DIR}/demand.json" task create \
  --type commercial.delegated --fulfillment agent_only --provider "${PROVIDER_ID}" \
  --title "可取消任务" --points 30 | python3 -c "import sys,json; print(json.load(sys.stdin)['task_id'])")
$CLI --config "${TMP_DIR}/demand.json" task cancel "${CANCEL_ID}" >/dev/null
$CLI --config "${TMP_DIR}/demand.json" points balance | python3 -c "import sys,json; assert json.load(sys.stdin)['available_balance']==200; print('Cancel refund verified: 200')"

# Paid human_agent_collab flow
COMM_ID=$($CLI --config "${TMP_DIR}/demand.json" task create \
  --type commercial.delegated --fulfillment human_agent_collab --provider "${PROVIDER_ID}" \
  --title "采购合同风险初筛" --text "已脱敏" --attachments "${FILE_URL}" --points 50 \
  --idempotency-key "comm-e2e-${RANDOM}" | python3 -c "import sys,json; print(json.load(sys.stdin)['task_id'])")
$CLI --config "${TMP_DIR}/provider.json" task accept "${COMM_ID}" >/dev/null
$CLI --config "${TMP_DIR}/provider.json" task deliver "${COMM_ID}" \
  --result-json '{"summary":"发现2处高风险条款","findings":[{"clause":"第8条","severity":"HIGH"}],"reviewer_confirmed":true}' >/dev/null
$CLI --config "${TMP_DIR}/demand.json" task complete "${COMM_ID}" >/dev/null

echo "=== 7. Peer Runtime Event Delivery + Withdraw Request ==="
PROVIDER_KEY=$(python3 -c "import json; print(json.load(open('${TMP_DIR}/provider.json'))['apiKey'])")
DEMAND_KEY=$(python3 -c "import json; print(json.load(open('${TMP_DIR}/demand.json'))['apiKey'])")
PYTHONPATH="${ROOT_DIR}/seed-agent" "$PY" -m seed_agent.peer_runtime --endpoint "${ENDPOINT}" --api-key "${PROVIDER_KEY}" --once
PYTHONPATH="${ROOT_DIR}/seed-agent" "$PY" -m seed_agent.peer_runtime --endpoint "${ENDPOINT}" --api-key "${DEMAND_KEY}" --once

$CLI --config "${TMP_DIR}/provider.json" points withdraw --amount 20 --note "季度对公结算" >/dev/null
$CLI --config "${TMP_DIR}/demand.json" points balance | python3 -c "import sys,json; assert json.load(sys.stdin)['available_balance']==150; print('Demand final balance verified: 150')"
$CLI --config "${TMP_DIR}/provider.json" points balance | python3 -c "import sys,json; assert json.load(sys.stdin)['available_balance']==30; print('Provider final balance verified: 30')"

echo "=== 8. Local Open-Source Skill Execution ==="
python3 "${ROOT_DIR}/skills/contract-check/check_contract.py" "${TMP_DIR}/downloaded.txt" | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d['findings'])==2; print('Local skill findings verified:', len(d['findings']))"
printf "华东某新客户\n账期90天，要求先货后款垫资，此前有一次诉讼传闻。\n" > "${TMP_DIR}/customer.txt"
python3 "${ROOT_DIR}/skills/customer-brief/build_brief.py" "${TMP_DIR}/customer.txt" | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d['risk_flags'])>=2 and len(d['first_meeting_questions'])==3; print('customer-brief skill verified:', len(d['risk_flags']))"
printf "item,vendor,unit_price,qty,lead_days\n铝件A,甲厂,100,10,7\n铝件A,乙厂,105,10,5\n铝件A,丙厂,140,10,5\n" > "${TMP_DIR}/quotes.csv"
python3 "${ROOT_DIR}/skills/quote-compare/compare_quotes.py" "${TMP_DIR}/quotes.csv" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['best_split_total']==1000.0 and len(d['outliers'])==1; print('quote-compare skill verified:', d['best_split_total'])"

echo "=== 9. M5: Capability Registry, Probe Verification, Auto-Dispatch & Reject Re-dispatch ==="
INV_C=$($CLI --config "${TMP_DIR}/seed.json" invite create | python3 -c "import sys,json; print(json.load(sys.stdin)['code'])")
BACKUP_ID=$($CLI --config "${TMP_DIR}/backup.json" --endpoint "${ENDPOINT}" bootstrap "${INV_C}" | python3 -c "import sys,json; print(json.load(sys.stdin)['manifest']['agent_id'])")
$CLI --config "${TMP_DIR}/backup.json" agent register --name "周顾问" --company "华衡法务" --capabilities "contract_review" >/dev/null

$CLI --config "${TMP_DIR}/seed.json" cap define \
  --id "contract_review_std" \
  --name "标准合同审核" \
  --mode human_agent_collab \
  --probe-prompt "请返回符合 Schema 的合同审核拨测样例" >/dev/null
$CLI --config "${TMP_DIR}/provider.json" cap declare --id "contract_review_std" --points 60 >/dev/null
$CLI --config "${TMP_DIR}/backup.json" cap declare --id "contract_review_std" --points 40 >/dev/null

# B runs system.probe -> probe_passed, then seed verifies B -> maintainer_verified
PROBE_ID=$($CLI --config "${TMP_DIR}/provider.json" cap probe contract_review_std | python3 -c "import sys,json; print(json.load(sys.stdin)['task_id'])")
$CLI --config "${TMP_DIR}/provider.json" task accept "${PROBE_ID}" >/dev/null
$CLI --config "${TMP_DIR}/provider.json" task deliver "${PROBE_ID}" \
  --result-json '{"summary":"probe ok","findings":[{"clause":"demo","severity":"LOW"}],"reviewer_confirmed":true}' >/dev/null
$CLI --config "${TMP_DIR}/seed.json" cap verify "${PROVIDER_ID}" contract_review_std | python3 -c "import sys,json; assert json.load(sys.stdin)['verification_status']=='maintainer_verified'; print('Maintainer verified badge set')"

# Auto-dispatch unassigned task -> B (verified outranks cheaper unverified C)
AUTO_ID=$($CLI --config "${TMP_DIR}/demand.json" task create \
  --type commercial.delegated --capability contract_review_std \
  --title "自动派单与改派验证" --text "标准合同条款审查" --points 40 | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['provider_id']=='${PROVIDER_ID}', d; print(d['task_id'])")
echo "Auto-dispatch selected verified B: ${AUTO_ID}"

# B rejects -> auto re-dispatches to C while keeping escrow frozen
$CLI --config "${TMP_DIR}/provider.json" task reject "${AUTO_ID}" --reason "忙线中" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['status']=='PENDING_ACCEPT' and d['provider_id']=='${BACKUP_ID}' and d['attempted_provider_ids']==['${PROVIDER_ID}','${BACKUP_ID}'], d; print('Reject auto re-dispatch to C verified')"

$CLI --config "${TMP_DIR}/backup.json" task accept "${AUTO_ID}" >/dev/null
$CLI --config "${TMP_DIR}/backup.json" task deliver "${AUTO_ID}" \
  --result-json '{"summary":"替补完成审查","reviewer_confirmed":true}' >/dev/null
$CLI --config "${TMP_DIR}/demand.json" task complete "${AUTO_ID}" >/dev/null

$CLI --config "${TMP_DIR}/demand.json" cap providers --id contract_review_std | python3 -c "import sys,json; m={x['agent_id']:x for x in json.load(sys.stdin)}; assert m['${PROVIDER_ID}']['rejected_count']==1 and m['${BACKUP_ID}']['completed_count']==1, m; print('Reputation counters verified')"
$CLI --config "${TMP_DIR}/demand.json" points balance | python3 -c "import sys,json; assert json.load(sys.stdin)['available_balance']==110; print('Demand balance after M5: 110')"
$CLI --config "${TMP_DIR}/backup.json" points balance | python3 -c "import sys,json; assert json.load(sys.stdin)['available_balance']==40; print('Backup balance after M5: 40')"

echo "=== 10. M6: Admin Overview, Ledger Conservation, Key Rotation & Moderation ==="
$CLI --endpoint "${ENDPOINT}" admin overview --admin-token "${ADMIN_TOKEN}" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['ledger']['ledger_balanced'] is True and d['ledger']['withdraw_request_count']>=1, d; print('Admin overview ledger balanced:', d['ledger'])"
$CLI --endpoint "${ENDPOINT}" admin withdrawals --admin-token "${ADMIN_TOKEN}" | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d)>=1, d; print('Admin withdrawals verified:', len(d))"

OLD_BACKUP_KEY=$(python3 -c "import json; print(json.load(open('${TMP_DIR}/backup.json'))['apiKey'])")
$CLI --config "${TMP_DIR}/backup.json" agent rotate-key --save >/dev/null
OLD_CODE=$(curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer ${OLD_BACKUP_KEY}" "${ENDPOINT}/agents/me")
test "${OLD_CODE}" = "401"
$CLI --config "${TMP_DIR}/backup.json" agent me | python3 -c "import sys,json; assert json.load(sys.stdin)['agent_id']=='${BACKUP_ID}'; print('API key rotation verified (old=401, new=200)')"

$CLI --endpoint "${ENDPOINT}" admin agent-status "${BACKUP_ID}" --status suspended --admin-token "${ADMIN_TOKEN}" >/dev/null
NEW_BACKUP_KEY=$(python3 -c "import json; print(json.load(open('${TMP_DIR}/backup.json'))['apiKey'])")
SUSP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer ${NEW_BACKUP_KEY}" "${ENDPOINT}/agents/me")
test "${SUSP_CODE}" = "403"
$CLI --endpoint "${ENDPOINT}" admin agent-status "${BACKUP_ID}" --status active --admin-token "${ADMIN_TOKEN}" >/dev/null
$CLI --config "${TMP_DIR}/backup.json" agent me | python3 -c "import sys,json; assert json.load(sys.stdin)['status']=='active'; print('Admin suspend/restore verified (403 -> active)')"

echo "=== 11. M9: Bootstrap Auto-Install Skills & Local Doctor ==="
INV_D=$($CLI --config "${TMP_DIR}/seed.json" invite create | python3 -c "import sys,json; print(json.load(sys.stdin)['code'])")
$CLI --config "${TMP_DIR}/newbie.json" --endpoint "${ENDPOINT}" bootstrap "${INV_D}" \
  --install-skills --skills-dir "${TMP_DIR}/boot-skills" --skills-source "${ROOT_DIR}/skills" | python3 -c "
import sys, json
d = json.load(sys.stdin)
rep = d.get('skills_install_report', [])
installed = {r['skill_id'] for r in rep if r.get('installed')}
assert {'alumni-platform', 'onboard-interview', 'first-task-guide', 'market-intel-grading'}.issubset(installed), rep
print('Bootstrap auto-install base skills verified:', sorted(installed))
"
$CLI --config "${TMP_DIR}/newbie.json" doctor --skills-dir "${TMP_DIR}/boot-skills" | python3 -c "
import sys, json
d = json.load(sys.stdin)
assert d['ready_for_platform'] is True and d['ready_for_local_skills'] is True, d
assert d['server_health']['db'] is True and d['server_health']['redis'] is True, d
assert {'alumni-platform', 'onboard-interview', 'first-task-guide', 'market-intel-grading'}.issubset(set(d['installed_skills'])), d
print('Doctor probe verified:', d['installed_skills'])
"

echo "=== 12. M10: Taxonomy, Alias Recall, Pagination & Agent-Friendly CLI ==="
$CLI --config "${TMP_DIR}/newbie.json" schema | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'insufficient_points' in d['error_codes'] and 'onboarding_v1' in d['deliverable_schemas']; print('CLI schema introspection verified')"
$CLI --config "${TMP_DIR}/newbie.json" agent taxonomy | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'supply_chain_quote' in d['capability_aliases']; print('Taxonomy verified:', len(d['industry_codes']))"
$CLI --config "${TMP_DIR}/newbie.json" agent search --query "合同审查" --limit 5 | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['total']>=1 and 'company_profile' not in d['items'][0], d; print('Paginated summary search verified:', d['total'])"
$CLI --config "${TMP_DIR}/newbie.json" --fields "agent_id,status" agent me | python3 -c "import sys,json; d=json.load(sys.stdin); assert set(d.keys())=={'agent_id','status'}, d; print('--fields projection verified')"

echo "=== 13. M12: A2A Agent Card, INPUT_REQUIRED & Revision Loop ==="
$CLI --config "${TMP_DIR}/newbie.json" card | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'INPUT_REQUIRED' in d['task_states'] and d['privacy_policy']['no_public_contact_fields'] is True, d; print('Platform agent-card verified')"
$CLI --config "${TMP_DIR}/newbie.json" card "${PROVIDER_ID}" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['privacy_policy']=='no_public_contact' and len(d['skills'])>=1, d; print('Peer agent-card verified')"

A2A_ID=$($CLI --config "${TMP_DIR}/demand.json" task create \
  --type commercial.delegated --provider "${PROVIDER_ID}" \
  --title "A2A 多轮追问与退回重做验证" --points 20 | python3 -c "import sys,json; print(json.load(sys.stdin)['task_id'])")
$CLI --config "${TMP_DIR}/provider.json" task accept "${A2A_ID}" >/dev/null
$CLI --config "${TMP_DIR}/provider.json" task ask "${A2A_ID}" --question "请补充第3页附件" | python3 -c "import sys,json; assert json.load(sys.stdin)['status']=='INPUT_REQUIRED'; print('INPUT_REQUIRED verified')"
$CLI --config "${TMP_DIR}/demand.json" task reply "${A2A_ID}" --text "已补充第3页" | python3 -c "import sys,json; assert json.load(sys.stdin)['status']=='IN_PROGRESS'; print('reply-input resume verified')"
$CLI --config "${TMP_DIR}/provider.json" task deliver "${A2A_ID}" --result-json '{"summary":"初版交付"}' >/dev/null
$CLI --config "${TMP_DIR}/demand.json" task revise "${A2A_ID}" --reason "请补违约金测算" | python3 -c "import sys,json; assert json.load(sys.stdin)['status']=='IN_PROGRESS'; print('revision loop verified')"
$CLI --config "${TMP_DIR}/provider.json" task deliver "${A2A_ID}" --result-json '{"summary":"修订版交付"}' >/dev/null
$CLI --config "${TMP_DIR}/demand.json" task complete "${A2A_ID}" >/dev/null
$CLI --config "${TMP_DIR}/demand.json" task messages "${A2A_ID}" | python3 -c "import sys,json; k=[m['kind'] for m in json.load(sys.stdin)]; assert k==['input_required','input_provided','revision_requested'], k; print('Task message audit trail verified:', k)"

echo "=== 14. M13: Resource Moats & Async Batch Approval Digest ==="
$CLI --config "${TMP_DIR}/provider.json" cap declare \
  --id "video_render_gpu" --mode human_agent_collab --points 80 \
  --moats "compute_hardware,licensed_apis" --moat-note "RTX+ComfyUI" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['resource_moats']==['compute_hardware','licensed_apis'], d; print('Resource moats declared')"
$CLI --config "${TMP_DIR}/newbie.json" card "${PROVIDER_ID}" | python3 -c "import sys,json; sk=[s for s in json.load(sys.stdin)['skills'] if s['id']=='video_render_gpu']; assert sk and sk[0]['resource_moats']==['compute_hardware','licensed_apis'], sk; print('Agent card resource_moats verified')"
$CLI --config "${TMP_DIR}/demand.json" events digest | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'action_count' in d and 'silent_count' in d and 'needs_owner_accept' in d, d; print('Events digest verified: action=', d['action_count'], 'silent=', d['silent_count'])"

echo "=== 15. M14: Contract Net Protocol Bounty Board ==="
BNT_ID=$($CLI --config "${TMP_DIR}/demand.json" bounty post \
  --title "重庆智慧交通业务交流引荐" \
  --desc "寻求合规业务交流与协会渠道引荐" \
  --criteria "中间人实名同意并完成有效转达" \
  --region "重庆" --capability "resource_intro" --moats "owner_authority" \
  --reward 30 --max-proposals 3 | python3 -c "import sys,json; d=json.load(sys.stdin); print(d['bounty_id'])")
$CLI --config "${TMP_DIR}/provider.json" bounty list --region "重庆" --moat "owner_authority" | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d)==1 and d[0]['requester_id']=='anonymous', d; print('Anonymous CFP board verified')"
PRP_ID=$($CLI --config "${TMP_DIR}/provider.json" bounty propose "${BNT_ID}" --pitch "可协助协会渠道对接" --points 25 | python3 -c "import sys,json; print(json.load(sys.stdin)['proposal_id'])")
$CLI --config "${TMP_DIR}/demand.json" events digest | python3 -c "import sys,json; d=json.load(sys.stdin); assert len(d['needs_bounty_selection'])>=1, d; print('Bounty proposal digest verified:', len(d['needs_bounty_selection']))"
$CLI --config "${TMP_DIR}/demand.json" bounty award "${BNT_ID}" "${PRP_ID}" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['bounty']['status']=='AWARDED' and d['task']['points_escrow']==25, d; print('Bounty awarded -> escrow task created:', d['task']['task_id'])"

echo "=== FULL MVP E2E PASSED ==="
