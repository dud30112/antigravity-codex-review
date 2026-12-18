import { mcpBridge } from "./mcp";
import { escapeHtml as esc } from "./markdown";
import type { Assignment } from "./types";

export function panel(title: string): HTMLDialogElement {
  const dialog = document.createElement("dialog");
  dialog.className = "review-panel";
  dialog.innerHTML = `<header><strong>${esc(title)}</strong><button type="button" class="action-btn">关闭</button></header><section>正在读取…</section>`;
  dialog.querySelector("button")!.onclick = () => dialog.close();
  dialog.onclose = () => dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

function card(row: Assignment): string {
  return `<article><strong>${esc(row.title)}</strong>
    <div>${esc(row.source || "未知来源")} · ${esc(row.id)}</div>
    <div>工作目录　${esc(row.folder || "未知")}</div>
    ${row.cwd && row.cwd !== row.folder ? `<div>运行路径　${esc(row.cwd)}</div>` : ""}
    <div>所属项目　${esc(row.project || "未绑定")}${row.matched ? " · 路径匹配" : ""}</div>
    <div>侧边分组　${esc(row.section || "无")}</div>
    <b>${esc(row.problems.join(" · "))}</b>
    ${Object.entries(row.choices).map(([key, label]) => `<label><input type="checkbox" data-id="${esc(row.id)}" value="${esc(key)}">${esc(label)}</label>`).join("")}
  </article>`;
}

export async function showOrganization(id: string, onChange: () => void) {
  const dialog = panel(id ? "会话归属诊断" : "分发会话整理");
  const body = dialog.querySelector("section")!;
  const button = (text: string, run: () => void) => {
    const btn = document.createElement("button");
    btn.className = "action-btn";
    btn.textContent = text;
    btn.onclick = run;
    body.append(btn);
    return btn;
  };
  async function run(action = "scan", token?: string) {
    const choices = Array.from(body.querySelectorAll<HTMLInputElement>("input:checked"),
      el => ({id: el.dataset.id!, choice: el.value}));
    body.textContent = action === "apply" ? "正在核验并执行…" : "正在读取…";
    try {
      const res = await mcpBridge.callTool<{rows?: Assignment[]; lines?: string[]; token?: string}>(
        "review_organization", {session_id: id, action, selections: choices, token}
      );
      if (action === "apply") onChange();
      if (res.rows) {
        const flagged = res.rows.filter(row => row.problems.length).length;
        body.innerHTML = `<div>已检查 ${res.rows.length} 条 · ${flagged} 条需关注</div>
          <small>只扫描，勾选后可预览。移出分组保留项目。撤销将恢复归属，组内顺序可能变化。</small>
          ${res.rows.map(card).join("") || "暂无记录"}`;
        const preview = button("预览选中操作", () => void run("preview"));
        preview.disabled = true;
        body.onchange = () => {preview.disabled = !body.querySelector("input:checked");};
      } else {
        body.innerHTML = (res.lines ?? []).map(line => `<article>${esc(line)}</article>`).join("");
        if (res.token) button("确认执行上述操作", () => void run("apply", res.token));
      }
    } catch (error) {
      body.textContent = String(error);
    }
    button("重新扫描", () => void run());
  }
  await run();
}
