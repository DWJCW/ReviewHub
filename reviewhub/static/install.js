'use strict';

const key = 'reviewhub-language';
const selector = document.getElementById('language');
const labels = [...document.querySelectorAll('[data-text]')];
const translations = {
  en: {
    ...Object.fromEntries(labels.map(node => [node.dataset.text, node.textContent])),
    language: 'Language', copied: 'Copied', manual: 'Copy the selected text manually'
  },
  'zh-CN': {
    title: '接入 Agent · ReviewHub',
    library: '返回文档库 ↗',
    language: '语言',
    eyebrow: 'REVIEW HUB　 /　 设备',
    heading: '把这台电脑接入文档库',
    intro: '先用本人账号连接 Tailscale。本机 Agent 可以发布文档、查看跨版本批注、听取录音并回复。手机浏览和提问无需安装客户端。',
    send: '发给新设备上的 Agent',
    inviteStart: '请按 ',
    inviteEnd: ' 的说明安装 ReviewHub Skill 和 MCP 服务，验证能否列出工作区。安装时不要上传本机文件。',
    copyInvite: '复制安装指令',
    terminalHeading: '在终端安装',
    requirements: '支持 macOS 和 Linux，需 Python 3.11 或更新版本及 curl。安装器会校验下载摘要，在用户目录安装客户端和技能，为检测到的 Codex 与 agy 注册本地 stdio MCP 服务。修改配置前会保留备份。安装不会上传文件，也不会给模型发送录音。',
    terminal: '终端',
    copyCommand: '复制命令',
    copied: '已复制',
    manual: '请手动复制选中内容',
    download: '下载 reviewhub.pyz',
    upgrade: '更新已有设备',
    updateHint: '对 Agent 说“更新 ReviewHub”即可。旧版客户端请重新执行上方安装命令。ZIP 仅含 Skill，手动安装时解压到技能目录。',
    skillZip: '下载 Skill 压缩包 (.zip)',
    skill: '阅读 Skill 原文',
    readonlyStart: '只读接入时，将上述命令中的 ',
    readonlyMiddle: ' 改为 ',
    readonlyEnd: '。',
    digest: '安装包 SHA-256',
    project: '从项目目录开始',
    firstTask: '安装后重新打开 Agent 或新开会话，试试说「用 ReviewHub 列出我的工作区」。选定工作区后，可以让它记住项目对应关系。',
    previewStart: '最后一步仅预览项目中的 ',
    previewEnd: '。确认范围后执行 ',
    scope: ' 发布。工作区用于归类文档，同一账号的设备均可读写。请只给可信的 Agent 接入。'
  },
  de: {
    title: 'Agenten verbinden · ReviewHub',
    library: 'Zur Bibliothek ↗',
    language: 'Sprache',
    eyebrow: 'REVIEW HUB　 /　 GERÄTE',
    heading: 'Diesen Computer mit der Bibliothek verbinden',
    intro: 'Verbinde dich zuerst über dein eigenes Tailscale-Konto. Dein lokaler Agent kann Dokumente veröffentlichen, Kommentare zu allen Versionen lesen, Aufnahmen anhören und antworten. Auf dem Smartphone kannst du ohne Installation des Clients lesen und Fragen stellen.',
    send: 'An den Agenten auf dem neuen Gerät senden',
    inviteStart: 'Installiere den ReviewHub-Skill und den MCP-Server gemäß der Anleitung unter ',
    inviteEnd: ' und prüfe, ob du die Arbeitsbereiche auflisten kannst. Lade bei der Installation keine lokalen Dateien hoch.',
    copyInvite: 'Anweisung kopieren',
    terminalHeading: 'Im Terminal installieren',
    requirements: 'Du benötigst macOS oder Linux, Python 3.11 oder neuer und curl. Das Installationsprogramm prüft die Prüfsumme des Downloads und installiert Client und Skill in deinem Benutzerverzeichnis. Es registriert einen lokalen MCP-Server über stdio für Codex und agy, sofern es diese Programme findet. Vor Änderungen sichert es die Konfiguration. Bei der Installation werden keine Dateien hochgeladen oder Aufnahmen an ein Modell gesendet.',
    terminal: 'Terminal',
    copyCommand: 'Befehl kopieren',
    copied: 'Kopiert',
    manual: 'Markierten Text manuell kopieren',
    download: 'reviewhub.pyz herunterladen',
    upgrade: 'Gerät aktualisieren',
    updateHint: 'Bitte den Agenten „ReviewHub aktualisieren“. Bei älteren Clients den Installationsbefehl erneut ausführen. Das ZIP enthält nur den Skill. Zur manuellen Installation im Skills-Ordner entpacken.',
    skillZip: 'Skill herunterladen (.zip)',
    skill: 'Skill lesen',
    readonlyStart: 'Für reinen Lesezugriff ersetze im obigen Befehl ',
    readonlyMiddle: ' durch ',
    readonlyEnd: '.',
    digest: 'SHA-256-Prüfsumme des Pakets',
    project: 'Im Projektverzeichnis starten',
    firstTask: 'Öffne deinen Agenten nach der Installation erneut oder starte eine neue Sitzung. Frage zum Beispiel „Kannst du meine Arbeitsbereiche in ReviewHub auflisten?“ Wähle einen Arbeitsbereich aus und bitte den Agenten, sich die Zuordnung zu diesem Projekt zu merken.',
    previewStart: 'Der letzte Befehl zeigt nur eine Vorschau der Dateien unter ',
    previewEnd: ' in deinem Projekt. Prüfe die Liste und veröffentliche die Dateien mit ',
    scope: '. Arbeitsbereiche helfen dir, Dokumente zu ordnen. Alle Geräte mit demselben Konto haben Lese- und Schreibzugriff. Verbinde nur Agenten, denen du vertraust.'
  }
};

function preferredLanguage() {
  try {
    const saved = localStorage.getItem(key);
    if (Object.hasOwn(translations, saved)) return saved;
  } catch { /* Local storage may be blocked. */ }
  const locale = navigator.language.toLowerCase().split('-')[0];
  return locale === 'zh' ? 'zh-CN' : locale === 'de' ? 'de' : 'en';
}

const copyStates = new Map();
function render(language) {
  const text = translations[language];
  selector.value = language;
  selector.setAttribute('aria-label', text.language);
  document.documentElement.lang = language;
  for (const node of labels) {
    node.textContent = text[copyStates.get(node)?.label || node.dataset.text];
  }
}
selector.addEventListener('change', () => {
  render(selector.value);
  try {
    localStorage.setItem(key, selector.value);
  } catch { /* The selected language still applies to this page. */ }
});
window.addEventListener('storage', event => {
  if (event.key === key || event.key === null) render(preferredLanguage());
});
window.addEventListener('pageshow', event => {
  if (event.persisted) render(preferredLanguage());
});
render(preferredLanguage());

for (const button of document.querySelectorAll('button[data-copy]')) {
  button.addEventListener('click', async () => {
    const target = document.getElementById(button.dataset.copy);
    clearTimeout(copyStates.get(button)?.timer);
    const state = {};
    copyStates.set(button, state);
    try {
      await navigator.clipboard.writeText(target.textContent);
      state.label = 'copied';
    } catch {
      if (copyStates.get(button) !== state) return;
      window.getSelection()?.selectAllChildren(target);
      state.label = 'manual';
    }
    if (copyStates.get(button) !== state) return;
    button.textContent = translations[selector.value][state.label];
    state.timer = setTimeout(() => {
      copyStates.delete(button);
      button.textContent = translations[selector.value][button.dataset.text];
    }, 2000);
  });
}
