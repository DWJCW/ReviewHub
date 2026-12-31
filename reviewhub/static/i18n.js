'use strict';

// The order in each row is Simplified Chinese, English and German.
const ReviewLocale = (() => {
  const messages = {
    pdfUpload: ['上传 PDF','Upload PDF','PDF hochladen'],
    pdfRevise: ['上传新版','Upload revision','Neue Version'],
    pdfPrevious: ['上一页','Previous page','Vorherige Seite'],
    pdfNext: ['下一页','Next page','Nächste Seite'],
    pdfPage: ['页码','Page number','Seitenzahl'],
    pdfOut: ['缩小','Zoom out','Verkleinern'],
    pdfIn: ['放大','Zoom in','Vergrößern'],
    pdfLoad: ['正在加载 PDF…','Loading PDF…','PDF wird geladen…'],
    pdfPageLoading: ['正在加载第 {page} 页…','Loading page {page}…','Seite {page} wird geladen…'],
    pdfRetry: ['重新加载 PDF','Retry PDF','PDF erneut laden'],
    pdfRefreshAction: ['刷新网页','Refresh page','Seite neu laden'],
    pdfRefreshPage: ['阅读器资源未加载，请刷新整个网页后重试','Reader assets could not load. Refresh the whole page.','Leserdateien konnten nicht geladen werden. Bitte die gesamte Seite neu laden.'],
    pdfFailure: ['PDF 加载失败，请重试；若仍失败，请刷新整个网页','PDF could not load. Retry, or refresh the whole page if needed.','PDF konnte nicht geladen werden. Bitte erneut versuchen oder die ganze Seite neu laden.'],
    noBookmarks: ['此 PDF 没有书签','No bookmarks in this PDF','Dieses PDF hat keine Lesezeichen'],
    bookmarkError: ['无法读取书签','Could not read bookmark','Lesezeichen nicht verfügbar'],
    pdfInvalid: ['无法打开 PDF，请检查文件是否损坏或加密','Cannot open PDF. Check for damage or encryption.','PDF kann nicht geöffnet werden. Datei beschädigt oder verschlüsselt?'],
    pdfCheck: ['检查 PDF…','Checking PDF…','PDF wird geprüft…'],
    pdfLimit: ['PDF 最大为 200 MiB','PDF limit is 200 MiB','Maximale PDF-Größe 200 MiB'],
    pdfDone: ['PDF 已上传至 {space}','PDF uploaded to {space}','PDF in {space} hochgeladen'],
    pdfConfirm: ['将 PDF 发布为《{title}》的新版本？旧版及批注将保留。','Publish a new PDF version of “{title}”? Earlier versions and comments will be kept.','Neue PDF-Version von „{title}“ veröffentlichen? Ältere Versionen und Kommentare bleiben erhalten.'],
    language: ['界面语言','Interface language','Sprache der Oberfläche'],
    appTitle: ['ReviewHub · 文章审阅','ReviewHub · Document review','ReviewHub · Dokumentprüfung'],
    backLibrary: ['返回文档库','Back to library','Zurück zur Bibliothek'],
    library: ['文档库','Library','Bibliothek'],
    chapters: ['章节目录','Contents','Inhalt'],
    chooseVersion: ['选择版本','Select version','Version wählen'],
    larger: ['放大正文字号','Enlarge text','Text vergrößern'],
    normal: ['恢复正文字号','Reset text size','Textgröße zurücksetzen'],
    refreshReader: ['刷新文章和批注','Refresh document and comments','Dokument und Kommentare aktualisieren'],
    refreshLibrary: ['刷新文档库','Refresh library','Bibliothek aktualisieren'],
    exportTitle: ['导出当前版本的批注 JSON','Export comments for this version as JSON','Kommentare dieser Version als JSON exportieren'],
    exportComments: ['导出批注','Export comments','Kommentare exportieren'],
    lockTitle: ['锁定并注销此浏览器的会话','Lock and end this browser session','Sperren und Browsersitzung beenden'],
    lock: ['锁定','Lock','Sperren'],
    connectionInfo: ['私网连接说明','About this connection','Informationen zur Verbindung'],
    focus: ['切换专注阅读','Toggle focus mode','Lesemodus umschalten'],
    private: ['私网连接','Private network','Privatnetz'],
    server: ['审阅服务器','Review server','Review-Server'],
    local: ['本机空间','Local','Lokal'],
    gateway: ['ReviewHub 通过 Tailscale 核验你的账号。每次访问文档或提交批注时，网关都会检查权限。','ReviewHub verifies your account through Tailscale. The gateway checks access each time you read a document or post a comment.','ReviewHub prüft dein Konto über Tailscale. Das Gateway prüft die Zugriffsrechte bei jedem Dokumentaufruf und jedem Kommentar.'],
    disconnect: ['如需停止访问，请关闭此页面并断开本机的 Tailscale 连接。','To end access, close this page and disconnect Tailscale on this device.','Um den Zugriff zu beenden, schließe diese Seite und trenne Tailscale auf diesem Gerät.'],
    close: ['关闭','Close','Schließen'],
    askTitle: ['请 AI 回答这条问题？','Ask AI to answer this question?','Diese Frage von KI beantworten lassen?'],
    askData: ['确认后，审阅服务器上的 Codex 客户端将把这条问题、随附的录音、最近六条回复、选文和正文节选发送给 OpenAI 模型处理。','If you confirm, the Codex client on the review server will send this question, any attached audio, the last six replies, the selection and an excerpt of the document to an OpenAI model.','Nach deiner Bestätigung sendet der Codex-Client auf dem Review-Server diese Frage, ggf. die Aufnahme, die letzten sechs Antworten, die Auswahl und einen Auszug aus dem Dokument an ein OpenAI-Modell.'],
    askReply: ['回答只追加到这条讨论，原文保持不变。你可以继续阅读，稍后查看回复。','The answer will appear in this thread. The document stays unchanged. You can keep reading while you wait.','Die Antwort erscheint in dieser Diskussion. Das Dokument bleibt unverändert. In der Zwischenzeit kannst du weiterlesen.'],
    askAgain: ['本次浏览中，在这条讨论内再次点击「AI 回答」会直接发送。换一条问题时会重新确认。','During this visit, clicking “Ask AI” again in this thread sends the request immediately. Other questions require separate confirmation.','Bei diesem Besuch sendet ein weiterer Klick auf „KI fragen“ in dieser Diskussion die Anfrage sofort. Andere Fragen erfordern eine eigene Bestätigung.'],
    cancel: ['取消','Cancel','Abbrechen'],
    confirmAsk: ['确认并提问','Confirm and send','Bestätigen und senden'],
    loading: ['正在打开审阅空间…','Opening ReviewHub…','ReviewHub wird geöffnet…'],
    unavailable: ['无法访问审阅空间','Cannot reach ReviewHub','ReviewHub ist nicht erreichbar'],
    retry: ['重试','Retry','Erneut versuchen'],
    activateBrowser: ['激活此浏览器','Activate this browser','Browser aktivieren'],
    activateHint: ['打开 ReviewHub 生成的激活链接，或输入一次性激活码。激活码在 10 分钟内有效。','Open the link generated by ReviewHub or enter a single-use code. The code expires after 10 minutes.','Öffne den von ReviewHub erstellten Link oder gib den Einmalcode ein. Der Code ist 10 Minuten gültig.'],
    activationCode: ['一次性激活码','One-time activation code','Einmaliger Aktivierungscode'],
    activate: ['激活并进入审阅','Activate and continue','Aktivieren und fortfahren'],
    activateNew: ['激活码已使用或过期？请在运行 ReviewHub 的电脑上生成新链接。','Code used or expired? Generate a new link on the computer running ReviewHub.','Code bereits verwendet oder abgelaufen? Erstelle auf dem Rechner mit ReviewHub einen neuen Link.'],
    workspaces: ['工作区','Workspaces','Arbeitsbereiche'],
    switchSpace: ['切换工作区','Switch workspace','Bereich wechseln'],
    newSpace: ['新建工作区','New workspace','Neuer Arbeitsbereich'],
    new: ['新建','New','Neu'],
    installAgent: ['接入 Agent','Connect agent','Agent einrichten'],
    renameSpace: ['重命名工作区','Rename workspace','Arbeitsbereich umbenennen'],
    rename: ['改名','Rename','Umbenennen'],
    resume: ['上次打开','Last opened','Zuletzt geöffnet'],
    search: ['搜索标题或文档 ID','Search by title or ID','Titel oder ID suchen'],
    pendingOnly: ['有待处理批注','Open comments','Offene Kommentare'],
    sorted: ['按最近更新排序','Recently updated first','Zuletzt geändert zuerst'],
    documentName: ['文档名称','Document','Dokument'],
    latestVersion: ['最新版本','Latest','Version'],
    openComments: ['待处理批注','Open comments','Offene Kommentare'],
    updated: ['最近更新','Last updated','Zuletzt geändert'],
    refresh: ['刷新','Refresh','Aktualisieren'],
    spaceName: ['工作区名称','Workspace name','Name des Arbeitsbereichs'],
    exampleName: ['例如，论文精读','e.g. Reading notes','z. B. Lesenotizen'],
    spaceId: ['工作区 ID','Workspace ID','Arbeitsbereichs-ID'],
    optional: ['（可选）','(optional)','(optional)'],
    autoId: ['留空自动生成','Leave blank to generate an ID','Leer lassen für automatische ID'],
    targetSpace: ['目标工作区','Destination workspace','Zielbereich'],
    save: ['保存','Save','Speichern'],
    document: ['文章','Document','Dokument'],
    documentContent: ['文章内容','Document content','Dokumentinhalt'],
    comments: ['批注','Comments','Kommentare'],
    write: ['写批注','Add comment','Kommentieren'],
    collapse: ['收起批注','Collapse comments','Kommentare ausblenden'],
    filter: ['筛选批注','Filter comments','Kommentare filtern'],
    all: ['全部','All','Alle'],
    open: ['待处理','Open','Offen'],
    resolved: ['已解决','Resolved','Erledigt'],
    newComment: ['新批注','New comment','Neuer Kommentar'],
    whole: ['全文','Document','Gesamtes Dokument'],
    goQuote: ['定位到选文','Go to passage','Zur Textstelle'],
    clearQuote: ['移除引用','Remove quote','Zitat entfernen'],
    question: ['提问','Question','Frage'],
    discuss: ['讨论','Discuss','Diskussion'],
    selectionTools: ['选文批注','Annotate selection','Auswahl kommentieren'],
    delete: ['删除','Delete','Streichen'],
    editComment: ['编辑批注','Edit comment','Kommentar bearbeiten'],
    edited: ['已编辑','Edited','Bearbeitet'],
    savedEdit: ['已保存修改','Changes saved','Änderungen gespeichert'],
    addRecording: ['继续录音','Add recording','Weitere Aufnahme'],
    clipInfo: ['{n}/8 段 · 共 {size} / 8 MiB','{n}/8 recordings · {size} / 8 MiB','{n}/8 Aufnahmen · {size} / 8 MiB'],
    clipLimit: ['每条批注最多 8 段语音，合计不超过 8 MiB。','Up to 8 recordings per comment, 8 MiB in total.','Maximal 8 Aufnahmen pro Kommentar mit insgesamt 8 MiB.'],
    deleteComment: ['删除批注','Delete comment','Kommentar löschen'],
    confirmDelete: ['永久删除这条批注？此操作无法撤销。','Permanently delete this comment? This cannot be undone.','Diesen Kommentar endgültig löschen? Dies kann nicht rückgängig gemacht werden.'],
    deleteReplies: ['同时删除 {n} 条回复。','Replies to be deleted as well: {n}.','Ebenfalls gelöschte Antworten: {n}.'],
    deleteRecording: ['同时删除随附录音。','The attached recording will also be deleted.','Die angehängte Aufnahme wird ebenfalls gelöscht.'],
    deleted: ['批注已删除','Comment deleted','Kommentar gelöscht'],
    edit: ['修改建议','Suggestion','Vorschlag'],
    commentBody: ['批注内容','Comment text','Kommentartext'],
    commentPlaceholder: ['写下想法，或录一段语音…','Write a comment or record a voice note…','Kommentar schreiben oder Sprachnotiz aufnehmen…'],
    micLevel: ['实时麦克风音量','Microphone level','Mikrofonpegel'],
    preview: ['试听录音','Preview recording','Aufnahme anhören'],
    deleteAudio: ['删除语音','Remove recording','Aufnahme entfernen'],
    record: ['录音','Record','Aufnehmen'],
    uploadTitle: ['上传音频（最大 8 MiB）','Upload audio (up to 8 MiB)','Audio hochladen (max. 8 MiB)'],
    upload: ['上传音频','Upload audio','Audio hochladen'],
    audio: ['音频','Audio','Audio'],
    submit: ['提交','Post','Senden'],

    // Dynamic controls, errors and notifications.
    deniedIdentity: ['未能验证 Tailscale 身份。请确认本机已连接 Tailscale，并使用本人的账号登录后重试。','Could not verify your identity. Connect to Tailscale with your own account and try again.','Die Identität konnte nicht bestätigt werden. Verbinde dich mit deinem Tailscale-Konto und versuche es erneut.'],
    deniedAccess: ['私网网关拒绝了访问。请确认使用的是获准访问的 Tailscale 账号和 ReviewHub 私网地址后重试。','Access denied. Check that you are using an authorized Tailscale account and the private ReviewHub address.','Zugriff verweigert. Prüfe, ob du ein zugelassenes Tailscale-Konto und die private ReviewHub-Adresse verwendest.'],
    serviceUnavailable: ['审阅服务暂时不可用，请稍后重试。','ReviewHub is temporarily unavailable. Try again later.','ReviewHub ist vorübergehend nicht verfügbar. Versuche es später erneut.'],
    offline: ['未能连接审阅服务。请检查网络和本机 Tailscale 连接，恢复后重试。','Cannot connect to ReviewHub. Check your network and Tailscale connection, then retry.','ReviewHub ist nicht erreichbar. Prüfe deine Netzwerk- und Tailscale-Verbindung und versuche es erneut.'],
    privateSession: ['私网连接由 Tailscale 管理。','Tailscale manages private access.','Tailscale verwaltet den privaten Zugriff.'],
    activationInvalid: ['激活码无效、已使用或已过期，请重新生成。','This code is invalid, used or expired. Generate a new one.','Dieser Code ist ungültig, verwendet oder abgelaufen. Erstelle einen neuen Code.'],
    requestFailed: ['请求失败（{status}）','Request failed ({status})','Anfrage fehlgeschlagen ({status})'],
    selection: ['选文','Selection','Auswahl'],
    commentSelection: ['批注选文','Comment on selection','Auswahl kommentieren'],
    backToTop: ['回到开头','Back to top','Zum Anfang'],
    unmatched: ['无法唯一定位这段选文，请在正文中核对。','The passage could not be located unambiguously. Check the document.','Die Textstelle ist nicht eindeutig. Bitte prüfe das Dokument.'],
    confirmLock: ['锁定会清除未提交的草稿，继续吗？','Lock this session and discard unsent drafts?','Sitzung sperren und ungesendete Entwürfe verwerfen?'],
    logoutFailed: ['未能确认会话已注销。请检查连接后再次锁定。','Sign-out was not confirmed. Check the connection and try locking again.','Abmeldung nicht bestätigt. Prüfe die Verbindung und sperre die Sitzung erneut.'],
    latest: ['最新版本 v{n}','Latest version v{n}','Neueste Version v{n}'],
    defaultSpace: ['默认工作区','Default workspace','Standardbereich'],
    ownerSpace: ['所属工作区','Workspace','Arbeitsbereich'],
    allDocs: ['全部文档','All documents','Alle Dokumente'],
    moveDocument: ['移动文档','Move document','Dokument verschieben'],
    move: ['移动','Move','Verschieben'],
    create: ['创建','Create','Erstellen'],
    moveHint: ['《{title}》的所有版本和批注将一起移出「{space}」。原文档链接保持不变。','All versions and comments for “{title}” will move out of “{space}”. The document link stays the same.','Alle Versionen und Kommentare zu „{title}“ werden aus „{space}“ verschoben. Der Dokumentlink bleibt gültig.'],
    createHint: ['工作区 ID 用于分享链接和 Agent 发布。创建后可修改名称。','Links and agent publishing use the workspace ID. You can change the name later.','Links und Agenten verwenden die Arbeitsbereichs-ID. Den Namen kannst du später ändern.'],
    renameHint: ['修改名称后，工作区 ID 和原有链接保持不变。','Renaming keeps the workspace ID and links unchanged.','Die Arbeitsbereichs-ID und alle Links bleiben beim Umbenennen erhalten.'],
    enterName: ['请输入工作区名称。','Enter a workspace name.','Gib einen Namen für den Arbeitsbereich ein.'],
    slugFormat: ['ID 请以小写字母或数字开头，可包含短横线和下划线，最多 48 个字符。','Use up to 48 lowercase letters, digits, hyphens or underscores. Start with a letter or digit.','Nutze bis zu 48 Kleinbuchstaben, Ziffern, Bindestriche oder Unterstriche. Beginne mit einem Buchstaben oder einer Ziffer.'],
    created: ['工作区已创建','Workspace created','Arbeitsbereich erstellt'],
    moved: ['已移入「{name}」','Moved to “{name}”','Nach „{name}“ verschoben'],
    renamed: ['工作区已重命名','Workspace renamed','Arbeitsbereich umbenannt'],
    savedRefresh: ['变更已保存，但未能加载文档列表。请刷新文档库。','Changes saved. Refresh the library to reload documents.','Änderungen gespeichert. Aktualisiere die Bibliothek, um die Dokumente neu zu laden.'],
    openBadge: ['{n} 条待处理','{n} open','{n} offen'],
    noneOpen: ['暂无待处理','None open','Keine offen'],
    moveTitle: ['移动《{title}》到其他工作区','Move “{title}” to another workspace','„{title}“ in einen anderen Arbeitsbereich verschieben'],
    found: ['找到 {n} 篇文档，共 {total} 篇','Showing {n} of {total}','{n} von {total} angezeigt'],
    documentsOne: ['{n} 篇文档','{n} document','{n} Dokument'],
    documentsMany: ['{n} 篇文档','{n} documents','{n} Dokumente'],
    pendingOne: ['{n} 条待处理批注','{n} open comment','{n} offener Kommentar'],
    pendingMany: ['{n} 条待处理批注','{n} open comments','{n} offene Kommentare'],
    stats: ['共 {docs} · 最新版本中有 {comments}','{docs} · {comments} on latest versions','{docs} · {comments} in aktuellen Versionen'],
    libraryError: ['无法打开文档库','Cannot open library','Bibliothek nicht verfügbar'],
    noResults: ['没有符合条件的文档','No matching documents','Keine passenden Dokumente'],
    noDocs: ['还没有文档','No documents yet','Noch keine Dokumente'],
    changeSearch: ['试试其他关键词，或清除筛选条件。','Try another search or clear the filters.','Versuche einen anderen Suchbegriff oder setze die Filter zurück.'],
    moveHere: ['在「全部文档」中点击移动，或让 Agent 向当前工作区发布文档。','Move a document here from All documents, or ask an agent to publish in this workspace.','Verschiebe ein Dokument aus „Alle Dokumente“ hierher oder bitte einen Agenten, eines in diesem Bereich zu veröffentlichen.'],
    publishFirst: ['通过 ReviewHub 发布第一篇文档后，刷新此页即可开始审阅。','Publish a document through ReviewHub, then refresh this page.','Veröffentliche ein Dokument über ReviewHub und lade die Seite erneut.'],
    viewAll: ['查看全部文档','View all documents','Alle Dokumente anzeigen'],
    resetFilters: ['清除筛选','Clear filters','Filter zurücksetzen'],
    confirmSwitch: ['切换会清除未提交的草稿，继续吗？','Switch and discard unsent drafts?','Wechseln und ungesendete Entwürfe verwerfen?'],
    stopFirst: ['请先结束录音','Stop recording first','Beende zuerst die Aufnahme'],
    documentMissing: ['未找到这篇文档，请从文档库选择。','Document not found. Choose one from the library.','Dokument nicht gefunden. Wähle ein Dokument aus der Bibliothek.'],
    spaceMissing: ['未找到该工作区，已显示全部文档。','Workspace not found. Showing all documents.','Arbeitsbereich nicht gefunden. Alle Dokumente werden angezeigt.'],
    libraryRefreshed: ['文档库已刷新','Library refreshed','Bibliothek aktualisiert'],
    updatedVersion: ['已刷新，可在版本菜单中查看新版','A newer version is available in the version menu.','Im Versionsmenü ist eine neuere Version verfügbar.'],
    refreshed: ['已刷新','Refreshed','Aktualisiert'],
    activationFailed: ['未能激活，请检查连接并重新打开激活链接。','Activation failed. Check the connection and reopen the activation link.','Aktivierung fehlgeschlagen. Prüfe die Verbindung und öffne den Aktivierungslink erneut.'],
    loadFailed: ['加载失败，请稍后重试。','Could not load. Try again later.','Laden fehlgeschlagen. Versuche es später erneut.'],
    enterCode: ['请输入一次性激活码。','Enter a one-time activation code.','Gib einen einmaligen Aktivierungscode ein.'],
    exportFailed: ['导出失败 · {reason}','Export failed · {reason}','Export fehlgeschlagen · {reason}'],
    exportedAudio: ['JSON 包含语音信息，不含音频文件','JSON includes audio metadata only.','JSON enthält nur die Metadaten der Aufnahmen.'],
    usePlayer: ['请使用播放器播放语音','Press play to hear the recording.','Starte die Wiedergabe im Audioplayer.'],
    replyPlaceholder: ['写下回复…','Write a reply…','Antwort schreiben…'],
    replyBody: ['回复内容','Reply text','Antworttext'],
    sendReply: ['发送回复','Send reply','Antwort senden'],
    copied: ['批注 ID 已复制','Comment ID copied','Kommentar-ID kopiert'],
    copyManually: ['请手动复制批注 ID','Copy the comment ID manually','Kommentar-ID manuell kopieren'],
    me: ['我','Me','Ich'],
    thinking: ['回答中','Answering','KI antwortet'],
    viewAnswer: ['查看回答','View answer','Antwort lesen'],
    ask: ['AI 回答','Ask AI','KI fragen'],
    waitingAnswer: ['正在等待 Codex 回答，可继续阅读','Waiting for Codex. You can keep reading.','Du kannst weiterlesen, während Codex antwortet.'],
    askTooltip: ['通过审阅服务器上的 Codex 客户端向 OpenAI 模型提问','Ask an OpenAI model via Codex on the review server','Ein OpenAI-Modell über Codex auf dem Review-Server fragen'],
    audioQuestion: ['语音提问','Voice question','Sprachfrage'],
    answerFailed: ['未能生成回答，请重试。','Could not generate an answer. Try again.','Keine Antwort erhalten. Versuche es erneut.'],
    answerUnknown: ['无法确认回答状态，请重试。','Could not check the answer status. Try again.','Status der Antwort konnte nicht geprüft werden. Bitte erneut versuchen.'],
    answerRefresh: ['回答已完成，请刷新讨论。','Answer ready. Refresh the discussion.','Antwort fertig. Aktualisiere die Diskussion.'],
    answerAdded: ['AI 回答已追加到讨论','AI answer added to the discussion','KI-Antwort zur Diskussion hinzugefügt'],
    answerExpired: ['回答任务已过期。请先刷新讨论，若尚无回答，可重试提问。','Request expired. Refresh the discussion and retry if there is no answer.','Anfrage abgelaufen. Aktualisiere die Diskussion und frage erneut, falls die Antwort fehlt.'],
    answerTimeout: ['等待超时，稍后重试可查询回答进度。','Timed out. Retry later to check progress.','Zeitüberschreitung. Versuche es später erneut, um den Fortschritt zu prüfen.'],
    answerReadError: ['回答已完成，暂时无法读取。请点击「查看回答」。','Answer ready but not yet accessible. Click “View answer”.','Die Antwort ist fertig, aber noch nicht verfügbar. Klicke auf „Antwort lesen“.'],
    listen: ['播放语音 · {size} KB','Play audio · {size} KB','Abspielen · {size} KB'],
    voiceDuration: ['播放语音 · {time}','Play audio · {time}','Abspielen · {time}'],
    voicePending: ['正在本地转写…','Transcribing locally…','Lokale Transkription läuft…'],
    voiceUnavailable: ['转写暂不可用，可播放原声','Transcript unavailable. Play the recording.','Transkript nicht verfügbar. Aufnahme abspielen.'],
    voiceLabel: ['自动转写','Auto transcript','Automatisches Transkript'],
    voiceMore: ['展开全文','Show more','Mehr anzeigen'],
    voiceLess: ['收起','Show less','Weniger anzeigen'],
    copyId: ['复制批注 ID','Copy comment ID','Kommentar-ID kopieren'],
    reply: ['回复','Reply','Antworten'],
    reopen: ['重新打开','Reopen','Erneut öffnen'],
    resolve: ['解决','Resolve','Erledigen'],
    first: ['留下第一条批注','Add the first comment','Erster Kommentar'],
    emptyFilter: ['此分类暂无批注','No comments in this view','Keine Kommentare in dieser Ansicht'],
    commentHint: ['划选正文，针对原文提问或讨论。\n也可以直接录音，评论全文。','Select a passage to start a discussion.\nOr record a note about the whole document.','Markiere eine Textstelle für die Diskussion.\nOder nimm eine Notiz zum Dokument auf.'],
    otherComments: ['切换到「全部」查看其他批注。','Choose “All” to see other comments.','Wähle „Alle“, um weitere Kommentare zu sehen.'],
    posted: ['批注已提交','Comment posted','Kommentar gesendet'],
    replied: ['回复已发送','Reply sent','Antwort gesendet'],
    changeTag: ['更改评论类别','Change comment category','Kommentarkategorie ändern'],
    tagUpdated: ['评论类别已更新','Comment category updated','Kommentarkategorie aktualisiert'],
    statusUpdated: ['状态已更新','Status updated','Status aktualisiert'],
    draftSaved: ['尚未确认提交，草稿已保留在此页。{reason}','Submission unconfirmed. Your draft is still on this page. {reason}','Senden nicht bestätigt. Dein Entwurf bleibt auf dieser Seite. {reason}'],
    permission: ['等待授权…','Waiting…','Warten…'],
    audioSize: ['音频为空或超过 8 MiB，请重新录制或选择更小的文件。','The recording is empty or exceeds 8 MiB. Record again or choose a smaller file.','Aufnahme leer oder größer als 8 MiB. Nimm sie erneut auf oder wähle eine kleinere Datei.'],
    formats: ['支持 MP3、M4A、MP4、WebM、Ogg 和 WAV 音频。','Use MP3, M4A, MP4, WebM, Ogg or WAV audio.','Nutze MP3, M4A, MP4, WebM, Ogg oder WAV.'],
    noRecorder: ['此浏览器无法录音，请使用回形针上传音频。','This browser cannot record. Attach audio with the paperclip.','Dieser Browser unterstützt keine Aufnahme. Füge Audio über die Büroklammer hinzu.'],
    interrupted: ['录音中断，请重试。','Recording interrupted. Try again.','Aufnahme unterbrochen. Versuche es erneut.'],
    stop: ['停止','Stop','Stopp'],
    microphone: ['无法开启麦克风，请检查权限，或用回形针上传音频。','Check microphone permissions or attach audio with the paperclip.','Prüfe den Mikrofonzugriff oder füge Audio über die Büroklammer hinzu.'],
    audioReadError: ['音频读取失败，请重试。','Cannot read audio. Try again.','Audio konnte nicht gelesen werden. Versuche es erneut.'],
    emptyComment: ['请输入批注或添加语音。','Write a comment or add audio.','Schreibe einen Kommentar oder füge Audio hinzu.'],
    missing: ['找不到文档、版本或批注','Document, version or comment not found.','Dokument, Version oder Kommentar nicht gefunden.'],
    conflict: ['请求与已保存内容冲突，请刷新后再试','The saved content changed. Refresh and try again.','Der gespeicherte Inhalt wurde geändert. Aktualisiere die Ansicht und versuche es erneut.'],
    invalid: ['请检查输入长度、音频格式和请求参数','Check the text length, audio format and request parameters.','Prüfe die Textlänge, das Audioformat und die Anfrageparameter.'],
    storage: ['存储暂时不可用，请稍后重试','Storage unavailable. Try again later.','Speicher vorübergehend nicht verfügbar. Versuche es später erneut.'],
    cookies: ['请清理无效的 Cookie','Clear invalid cookies and try again.','Lösche ungültige Cookies und versuche es erneut.'],
    origin: ['请使用指定的同源地址访问','Use the configured ReviewHub address.','Verwende die konfigurierte ReviewHub-Adresse.'],
    tooLarge: ['请求过大','Request too large.','Anfrage zu groß.'],
    genericFailure: ['生成失败，请重试。','Generation failed. Try again.','Erstellen fehlgeschlagen. Versuche es erneut.'],
    threadChanged: ['工作区或讨论已变化，请刷新后核对。','The workspace or thread has changed. Refresh and check again.','Der Bereich oder die Diskussion hat sich verändert. Aktualisiere die Ansicht und prüfe sie erneut.'],
    tryLater: ['暂时无法完成回答，请稍后再试。','Cannot complete this answer right now. Try again later.','Antwort zurzeit nicht möglich. Versuche es später erneut.'],
    temporary: ['暂时无法回答，请重试。','No answer available. Try again.','Keine Antwort verfügbar. Versuche es erneut.'],
    noPlainText: ['未获得有效的纯文本回答，请重试。','The model did not return a valid text answer. Try again.','Das Modell hat keine gültige Textantwort geliefert. Bitte erneut versuchen.'],
    unknown: ['未找到','Not found.','Nicht gefunden.'],
    largePayload: ['需要 JSON 请求和明确的长度','Send JSON with a known content length.','JSON mit Inhaltslänge erforderlich.'],
    noConnection: ['无法连接审阅服务，请检查连接后重试。','Unable to reach ReviewHub. Check the connection and try again.','ReviewHub ist nicht erreichbar. Prüfe die Verbindung und versuche es erneut.']
  };
  const storageKey = 'reviewhub-language';
  const locales = ['zh-CN','en','de'];
  let preferred;
  try { preferred = localStorage.getItem(storageKey); } catch {}
  const browser = navigator.language.toLowerCase().split('-')[0];
  let lang = locales.includes(preferred) ? preferred : browser === 'zh' ? 'zh-CN' : browser === 'de' ? 'de' : 'en';
  const lookup = new Map();
  for (const [id, row] of Object.entries(messages)) {
    for (const text of row) lookup.set(text,id);
  }
  function tr(key, values = {}) {
    const text = messages[key][locales.indexOf(lang)];
    return text.replace(/\{(\w+)\}/g, (match,name) => values[name] ?? match);
  }
  function translatedError(text) {
    const key = lookup.get(text);
    return key ? tr(key) : text;
  }

  // Capture static labels once, before the app inserts any user-provided content.
  // Never inspect the article frame, user strings or editable values for translation.
  const bindings = [];
  for (const node of document.querySelectorAll('title,body,body *')) {
    for (const attr of ['title','aria-label','placeholder']) {
      const id = lookup.get(node.getAttribute(attr));
      if (id) bindings.push(() => node.setAttribute(attr,tr(id)));
    }
    for (const child of node.childNodes) {
      if (child.nodeType !== Node.TEXT_NODE) continue;
      const source = child.nodeValue, id = lookup.get(source.trim());
      if (id) bindings.push(() => { child.nodeValue = source.replace(source.trim(), () => tr(id)); });
    }
  }
  const picker = document.querySelector('#language');
  function apply() {
    document.documentElement.lang = lang;
    for (const update of bindings) update();
    picker.value = lang;
    document.querySelector('#languageCode').textContent = lang === 'zh-CN' ? '中' : lang.toUpperCase();
  }
  apply();
  picker.addEventListener('change', () => {
    if (!locales.includes(picker.value)) return;
    lang = picker.value;
    try { localStorage.setItem(storageKey,lang); } catch {}
    apply();
    document.dispatchEvent(new Event('reviewhub-language'));
  });
  return {tr,translatedError,get lang(){return lang;}};
})();
