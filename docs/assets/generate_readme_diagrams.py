from pathlib import Path


OUT = Path(__file__).parent
FONT = "'Helvetica Neue', Helvetica, Arial, 'PingFang SC', 'Microsoft YaHei', sans-serif"


def svg(name: str, width: int, height: int, content: str) -> None:
    text = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">
<style>text{{font-family:{FONT};fill:#111827}}.title{{font-size:25px;font-weight:700}}.sub{{font-size:14px;fill:#6b7280}}.h{{font-size:14px;font-weight:700;fill:#4b5563;letter-spacing:1px}}.n{{font-size:16px;font-weight:600}}.s{{font-size:12px;fill:#6b7280}}</style>
<defs>
<marker id="blue" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto"><path d="M0 0L10 3.5L0 7Z" fill="#2563eb"/></marker>
<marker id="green" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto"><path d="M0 0L10 3.5L0 7Z" fill="#16a34a"/></marker>
</defs><rect width="{width}" height="{height}" fill="#fff"/>{content}</svg>'''
    (OUT / name).write_text(text, encoding="utf-8")


layers = [(105, "1. 输入与服务层", "#eff6ff", "#bfdbfe", ["用户 / CLI / 前端", "FastAPI + SSE", "x-role / 区域权限"]),
          (245, "2. Team Skill 编排层", "#faf5ff", "#d8b4fe", ["State + Checkpoint", "Skill Router", "astream_events v2"]),
          (385, "3. Skill 专属能力层", "#f0fdfa", "#99f6e4", ["cube_data / general_chat", "Cube SemanticIndex", "Skill-specific tools"]),
          (525, "4. 执行与证据层", "#fff7ed", "#fdba74", ["CubeTools", "ExecutorRegistry", "EvidencePack + AuditStore"]),
          (665, "5. 数据层", "#f0fdf4", "#86efac", ["Cube API / Cube Store", "PostgreSQL", "sales / inventory views"])]
content = '<text x="48" y="48" class="title">Team Skill Orchestrator：一张图看懂</text><text x="48" y="74" class="sub">LangGraph 统一编排团队 Skill；Cube 只属于 cube_data Skill</text>'
for y, label, fill, stroke, nodes in layers:
    content += f'<rect x="32" y="{y}" width="1136" height="105" rx="14" fill="#f9fafb" stroke="#e5e7eb"/><text x="56" y="{y+28}" class="h">{label}</text>'
    for x, node in zip((70, 430, 790), nodes):
        content += f'<rect x="{x}" y="{y+40}" width="300" height="48" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/><text x="{x+150}" y="{y+70}" text-anchor="middle" class="n">{node}</text>'
for y1, y2, color, marker in ((193, 245, '#2563eb', 'blue'), (333, 385, '#9333ea', 'blue'), (473, 525, '#16a34a', 'green'), (613, 665, '#16a34a', 'green')):
    xs = (220,) if y1 == 613 else (220, 580, 940)
    for x in xs:
        content += f'<path d="M{x} {y1}V{y2}" stroke="{color}" stroke-width="2.5" fill="none" marker-end="url(#{marker})"/>'
content += '<path d="M730 437C1080 437 1080 180 940 180" stroke="#9333ea" stroke-width="1.8" stroke-dasharray="6 4" fill="none" marker-end="url(#blue)"/><text x="970" y="310" class="s" transform="rotate(-90 970 310)">Planner context / metadata</text><rect x="48" y="790" width="1100" height="32" rx="8" fill="#f9fafb" stroke="#e5e7eb"/><text x="64" y="811" class="s">蓝色：请求与编排　紫色：模型/语义上下文　绿色：查询与数据　橙色：证据与审计</text>'
svg("cube-data-agent-readme-overview.svg", 1200, 840, content)

content = '<text x="48" y="48" class="title">一次请求怎么走：先路由，再进入 Skill</text><text x="48" y="74" class="sub">只有 cube_data Skill 才加载 Cube 语义；其他 Skill 走自己的工具链</text>'
steps = [(80, '问题', '用户问题', '#eff6ff', '#bfdbfe'), (220, '路由', 'Team Skill Router', '#faf5ff', '#d8b4fe'), (360, '分支', 'cube_data / general_chat / other skills', '#faf5ff', '#d8b4fe'), (500, '数据 Skill', 'SemanticFrame / Cube Query / Validator', '#f0fdfa', '#99f6e4'), (640, '结果', 'Executor / EvidencePack / Answer', '#fff7ed', '#fdba74')]
for y, title, sub, fill, stroke in steps:
    content += f'<rect x="55" y="{y}" width="1090" height="92" rx="14" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/><text x="82" y="{y+29}" class="n">{title}</text><text x="260" y="{y+29}" class="s">{sub}</text>'
for y1, y2 in ((172, 220), (312, 360), (452, 500), (592, 640)):
    content += f'<path d="M600 {y1}V{y2}" stroke="#2563eb" stroke-width="2.5" fill="none" marker-end="url(#blue)"/>'
content += '<rect x="55" y="650" width="520" height="54" rx="12" fill="#f0fdf4" stroke="#86efac"/><text x="315" y="682" text-anchor="middle" class="n">cube_data → CubeTools → Cube Query</text><rect x="625" y="650" width="520" height="54" rx="12" fill="#fff7ed" stroke="#fdba74"/><text x="885" y="682" text-anchor="middle" class="n">general_chat → LLM Answer</text><path d="M440 640V660H315" stroke="#16a34a" stroke-width="2" fill="none" marker-end="url(#green)"/><path d="M760 640V660H885" stroke="#16a34a" stroke-width="2" fill="none" marker-end="url(#green)"/><rect x="55" y="112" width="300" height="58" rx="10" fill="#f9fafb" stroke="#e5e7eb"/><text x="205" y="136" text-anchor="middle" class="s">数据问题：查询销售额</text><text x="205" y="155" text-anchor="middle" class="s">→ cube_data</text><path d="M355 141H410V406H360" stroke="#9333ea" stroke-width="1.5" stroke-dasharray="5 4" fill="none" marker-end="url(#blue)"/><rect x="840" y="112" width="265" height="58" rx="10" fill="#f9fafb" stroke="#e5e7eb"/><text x="972" y="136" text-anchor="middle" class="s">通用问题：写请假邮件</text><text x="972" y="155" text-anchor="middle" class="s">→ general_chat</text><text x="64" y="750" class="s">审计旁路：Cube Skill 执行写入 query_bundle、result_hash、evidence_refs 和 run_event</text>'
svg("cube-data-agent-readme-request-flow.svg", 1200, 780, content)

content = '<text x="48" y="48" class="title">这套方案解决什么问题：P0–P3 演进图</text><text x="48" y="74" class="sub">从“能回答”逐步走向“可扩展、可追踪、可治理”</text>'
cols = [(55, 'P0 正确性', '#eff6ff', '#bfdbfe', 'EvidencePack', '完整结果集 / 根因贡献度', '事实纠错 + 可回放'), (345, 'P1 扩展性', '#f0fdfa', '#99f6e4', 'ExecutorRegistry', 'Skill → executor_type', '新增 Skill 不改主图'), (635, 'P2 语义与状态', '#faf5ff', '#d8b4fe', 'SemanticFrame', 'canonical ID / ai_context', '多轮状态可累积'), (925, 'P3 生产治理', '#fff7ed', '#fdba74', 'Audit + Auth', 'x-role / hash / run_event', '审计、权限、并发')]
for x, title, fill, stroke, a, b, c in cols:
    content += f'<rect x="{x}" y="120" width="240" height="390" rx="16" fill="{fill}" stroke="{stroke}" stroke-width="2"/><text x="{x+20}" y="158" class="h">{title}</text><line x1="{x+20}" y1="176" x2="{x+220}" y2="176" stroke="{stroke}"/><text x="{x+120}" y="226" text-anchor="middle" class="n">{a}</text><text x="{x+120}" y="278" text-anchor="middle" class="s">{b}</text><text x="{x+120}" y="340" text-anchor="middle" class="s">{c}</text><circle cx="{x+120}" cy="430" r="28" fill="#fff" stroke="{stroke}" stroke-width="2"/><text x="{x+120}" y="436" text-anchor="middle" class="h">✓</text>'
for x in (295, 585, 875):
    content += f'<path d="M{x} 315H{x+50}" stroke="#2563eb" stroke-width="2.5" marker-end="url(#blue)"/>'
content += '<rect x="55" y="548" width="1110" height="82" rx="12" fill="#f9fafb" stroke="#e5e7eb"/><text x="78" y="580" class="n">边界分工</text><text x="190" y="580" class="s">DeepSeek：理解与规划　|　LangGraph：状态、路由、事件　|　Python：确定性执行与校验　|　Cube：语义模型、查询和数据　|　PostgreSQL：业务事实</text><text x="78" y="606" class="s">原则：Team Router 先选择 Skill；只有 cube_data 的计划经过 Skill 约束、SemanticIndex 和 Validator 后才能触达 Cube。</text>'
svg("cube-data-agent-readme-roadmap.svg", 1200, 680, content)
print('generated svg')
