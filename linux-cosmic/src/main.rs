mod cli;
mod model;

use cosmic::app::{Core, Task};
use cosmic::iced::{
    Alignment, Length,
    widget::{self, button, column, container, row, scrollable, text, text_input, toggler},
};
use cosmic::{Application, Element};
use model::{age_text, display_title, Approval, Counts, Row, Settings, Snapshot};
use std::collections::{BTreeMap, BTreeSet};

fn main() -> cosmic::iced::Result {
    let settings = cosmic::app::Settings::default();
    cosmic::app::run::<App>(settings, ())
}

#[derive(Clone, Debug)]
enum Message {
    Tick,
    Refresh,
    Snapshot(Result<Snapshot, String>),
    ToggleSettings,
    ToggleHarness(String),
    ToggleShowAll(String),
    ToggleSubagents(String),
    SelectRow(String),
    FocusRow(String),
    CopyText(String),
    AckRow(String, String, String), // key, session_id, label
    NextDecision,
    PrevDecision,
    ReplyChoice(String, String, Option<i64>), // id, choice, generation
    ReplyTextChanged(String),
    ReplyFormChanged(String, String),
    SendChatReply(String),
    SendForm(String),
    ActionDone(Result<String, String>),
    FocusResolved(Result<(Vec<String>, String), String>),
    SettingShowSubagents(bool),
    SettingChatQuestions(bool),
    SettingDemoCards(bool),
    SettingNotifications(bool),
    SendTestNotification,
}

struct App {
    core: Core,
    snapshot: Option<Snapshot>,
    error: String,
    status: String,
    busy: bool,
    settings: Settings,
    collapsed: BTreeSet<String>,
    show_all: BTreeSet<String>,
    expanded_subagents: BTreeSet<String>,
    selected: Option<String>,
    decision_index: usize,
    chat_reply: String,
    form_answers: BTreeMap<String, String>,
    acked: BTreeSet<String>,
}

impl Default for App {
    fn default() -> Self {
        Self {
            core: Core::default(),
            snapshot: None,
            error: String::new(),
            status: "Starting…".into(),
            busy: false,
            settings: Settings::load(),
            collapsed: BTreeSet::new(),
            show_all: BTreeSet::new(),
            expanded_subagents: BTreeSet::new(),
            selected: None,
            decision_index: 0,
            chat_reply: String::new(),
            form_answers: BTreeMap::new(),
            acked: BTreeSet::new(),
        }
    }
}

impl Application for App {
    type Executor = cosmic::executor::Default;
    type Flags = ();
    type Message = Message;
    const APP_ID: &'static str = "dev.casey.overseer";

    fn core(&self) -> &Core {
        &self.core
    }

    fn core_mut(&mut self) -> &mut Core {
        &mut self.core
    }

    fn init(core: Core, _flags: Self::Flags) -> (Self, Task<Self::Message>) {
        let mut app = Self::default();
        app.core = core;
        (app, Task::perform(async { Message::Refresh }, |m| m))
    }

    fn subscription(&self) -> cosmic::iced::Subscription<Self::Message> {
        cosmic::iced::time::every(std::time::Duration::from_secs(5)).map(|_| Message::Tick)
    }

    fn update(&mut self, message: Self::Message) -> Task<Self::Message> {
        match message {
            Message::Tick | Message::Refresh => {
                if self.busy {
                    return Task::none();
                }
                self.busy = true;
                let settings = self.settings.clone();
                return Task::perform(
                    async move { cli::fetch_snapshot(&settings).await },
                    Message::Snapshot,
                );
            }
            Message::Snapshot(res) => {
                self.busy = false;
                match res {
                    Ok(snap) => {
                        self.status = status_line(&snap);
                        self.error = snap.approval_error.clone().unwrap_or_default();
                        self.snapshot = Some(snap);
                    }
                    Err(e) => {
                        self.error = e.clone();
                        self.status = e;
                    }
                }
            }
            Message::ToggleSettings => self.core.window.show_context = !self.core.window.show_context,
            Message::ToggleHarness(h) => {
                if !self.collapsed.insert(h.clone()) {
                    self.collapsed.remove(&h);
                }
            }
            Message::ToggleShowAll(h) => {
                if !self.show_all.insert(h.clone()) {
                    self.show_all.remove(&h);
                }
            }
            Message::ToggleSubagents(k) => {
                if !self.expanded_subagents.insert(k.clone()) {
                    self.expanded_subagents.remove(&k);
                }
            }
            Message::SelectRow(k) => self.selected = Some(k),
            Message::FocusRow(k) => {
                if let Some(row) = self.find_row(&k) {
                    return Task::perform(
                        async move { cli::resolve_focus(&row.focus).await },
                        Message::FocusResolved,
                    );
                }
            }
            Message::FocusResolved(res) => match res {
                Ok((args, label)) => {
                    return Task::perform(
                        async move { cli::spawn_focus(&args, &label).await },
                        Message::ActionDone,
                    );
                }
                Err(e) => {
                    self.status = e;
                    return Task::perform(async { Message::Refresh }, |m| m);
                }
            },
            Message::CopyText(t) => {
                return Task::perform(async move { cli::copy_text(t).await }, Message::ActionDone);
            }
            Message::AckRow(key, sid, label) => {
                return Task::perform(
                    async move { cli::ack_row(&key, &sid, &label).await },
                    Message::ActionDone,
                );
            }
            Message::NextDecision => {
                let n = self.approvals().len();
                if n > 0 {
                    self.decision_index = (self.decision_index + 1) % n;
                }
            }
            Message::PrevDecision => {
                let n = self.approvals().len();
                if n > 0 {
                    self.decision_index = (self.decision_index + n - 1) % n;
                }
            }
            Message::ReplyChoice(id, choice, generation) => {
                if let Some(a) = self.approvals().into_iter().find(|a| a.id == id).cloned() {
                    return Task::perform(
                        async move { cli::reply_choice(&a, &choice, generation).await },
                        Message::ActionDone,
                    );
                }
            }
            Message::ReplyTextChanged(v) => self.chat_reply = v,
            Message::ReplyFormChanged(k, v) => {
                self.form_answers.insert(k, v);
            }
            Message::SendChatReply(id) => {
                if let Some(a) = self.approvals().into_iter().find(|a| a.id == id).cloned() {
                    let text = self.chat_reply.clone();
                    self.chat_reply.clear();
                    return Task::perform(
                        async move { cli::reply_text(&a, text).await },
                        Message::ActionDone,
                    );
                }
            }
            Message::SendForm(id) => {
                if let Some(a) = self.approvals().into_iter().find(|a| a.id == id).cloned() {
                    let answers = self.form_answers.clone();
                    return Task::perform(
                        async move { cli::reply_form(&a, &answers).await },
                        Message::ActionDone,
                    );
                }
            }
            Message::ActionDone(res) => {
                match res {
                    Ok(m) => self.status = m,
                    Err(e) => self.status = format!("Error: {e}"),
                }
                return Task::perform(async { Message::Refresh }, |m| m);
            }
            Message::SettingShowSubagents(v) => {
                self.settings.show_subagents = v;
                let _ = self.settings.save();
            }
            Message::SettingChatQuestions(v) => {
                self.settings.chat_questions = v;
                let _ = self.settings.save();
            }
            Message::SettingDemoCards(v) => {
                self.settings.demo_cards = v;
                let _ = self.settings.save();
            }
            Message::SettingNotifications(v) => {
                self.settings.notifications = v;
                let _ = self.settings.save();
            }
            Message::SendTestNotification => {
                return Task::perform(async { cli::test_notification().await }, Message::ActionDone);
            }
        }
        Task::none()
    }

    fn view(&self) -> Element<'_, Self::Message> {
        let mut content = column().spacing(12).padding(12).width(Length::Fill);

        content = content.push(row()
            .spacing(8)
            .align_y(Alignment::Center)
            .push(text::title4("Overseer"))
            .push(text::body(self.status.clone()).width(Length::Fill))
            .push(button::icon(widget::icon::from_name("view-refresh-symbolic")).on_press(Message::Refresh))
            .push(button::icon(widget::icon::from_name("emblem-system-symbolic")).on_press(Message::ToggleSettings)));

        if !self.error.is_empty() {
            content = content.push(text::caption(format!("Error: {}", self.error)));
        }

        if self.core.window.show_context {
            content = content.push(self.settings_view());
        }

        content = content.push(self.decision_section());
        content = content.push(self.danger_section());
        content = content.push(self.sessions_section());
        content = content.push(self.detail_section());

        scrollable(content).into()
    }
}

impl App {
    fn rows(&self) -> Vec<Row> {
        let mut rows = self.snapshot.as_ref().map(|s| s.rows.clone()).unwrap_or_default();
        if self.settings.demo_cards {
            rows.push(model::demo_row());
        }
        rows
    }

    fn approvals(&self) -> Vec<Approval> {
        let mut a = self.snapshot.as_ref().map(|s| s.approvals.clone()).unwrap_or_default();
        if self.settings.demo_cards {
            a.extend(model::demo_approvals());
        }
        a
    }

    fn find_row(&self, key: &str) -> Option<Row> {
        self.snapshot.as_ref()?.rows.iter().find(|r| r.key == key).cloned()
    }
}

fn status_line(snap: &Snapshot) -> String {
    let c = snap.counts.as_ref().unwrap_or(&Counts::default());
    let a = snap.approvals.as_ref().map(|v| v.len()).unwrap_or(0);
    let mut text = format!("busy {} · wait {} · idle {} · decisions {}", c.busy, c.waiting, c.idle, a);
    if let Some(e) = &snap.approval_error {
        text.push_str(&format!(" · {e}"));
    }
    text
}

impl App {
    fn settings_view(&self) -> Element<'_, Message> {
        container(
            column()
                .spacing(8)
                .push(text::title4("Settings"))
                .push(
                    toggler(self.settings.show_subagents)
                        .label("Show subagent links")
                        .on_toggle(Message::SettingShowSubagents),
                )
                .push(
                    toggler(self.settings.chat_questions)
                        .label("Chat question cards (heuristic)")
                        .on_toggle(Message::SettingChatQuestions),
                )
                .push(
                    toggler(self.settings.notifications)
                        .label("Desktop notifications")
                        .on_toggle(Message::SettingNotifications),
                )
                .push(
                    toggler(self.settings.demo_cards)
                        .label("Demo cards (UI only, never sent)")
                        .on_toggle(Message::SettingDemoCards),
                )
                .push(button::standard("Send test notification").on_press(Message::SendTestNotification))
                .push(text::caption(
                    "Safety: explicit actions only, re-check before write, fail closed, local audit. Agent text is untrusted.",
                )),
        )
        .padding(10)
        .class(cosmic::theme::Container::Card)
        .into()
    }

    fn decision_section(&self) -> Element<'_, Message> {
        let approvals = self.approvals();
        let mut col = column().spacing(8).push(text::title4(format!(
            "Needs your decision ({})",
            approvals.len()
        )));
        if approvals.is_empty() {
            col = col.push(text::body("No decisions right now."));
        } else {
            let idx = self.decision_index.min(approvals.len() - 1);
            let a = approvals[idx].clone();
            col = col.push(
                row()
                    .spacing(8)
                    .align_y(Alignment::Center)
                    .push(text::caption(format!("Decision {} of {}", idx + 1, approvals.len())).width(Length::Fill))
                    .push(button::text("‹").on_press(Message::PrevDecision))
                    .push(button::text("›").on_press(Message::NextDecision)),
            );
            col = col.push(self.approval_card(&a));
        }
        container(col).padding(10).class(cosmic::theme::Container::Card).into()
    }

    fn approval_card(&self, a: &Approval) -> Element<'_, Message> {
        let mut col = column().spacing(6);
        let title = match a.kind.as_str() {
            "permission" => "Permission request",
            "form" => "Form question",
            "chat" => "Chat question (heuristic)",
            "hermes_approval" => "Hermes approval",
            "hermes_clarify" => "Hermes clarify",
            _ => "Decision",
        };
        col = col.push(text::body(format!("{title} · {}", a.agent)));
        if !a.action.is_empty() {
            col = col.push(text::body(a.action.clone()));
        }
        if !a.description.is_empty() {
            col = col.push(text::caption(a.description.clone()));
        }
        if !a.resources.is_empty() {
            let r = a
                .resources
                .iter()
                .take(6)
                .map(|s| format!("• {s}"))
                .collect::<Vec<_>>()
                .join("\n");
            col = col.push(text::caption(r));
        }
        col = col.push(text::caption("Untrusted agent content — verify before acting."));

        let mut actions = row().spacing(6).align_y(Alignment::Center);
        match a.kind.as_str() {
            "permission" | "hermes_approval" => {
                actions = actions
                    .push(button::suggested("Allow once").on_press(Message::ReplyChoice(
                        a.id.clone(),
                        "once".into(),
                        a.generation,
                    )))
                    .push(button::standard("Always allow…").on_press(Message::ReplyChoice(
                        a.id.clone(),
                        "always".into(),
                        a.generation,
                    )))
                    .push(button::destructive("Reject").on_press(Message::ReplyChoice(
                        a.id.clone(),
                        "reject".into(),
                        a.generation,
                    )));
                col = col.push(actions);
            }
            "hermes_clarify" => {
                for opt in a.options.iter().take(6) {
                    actions = actions.push(button::standard(opt.clone()).on_press(Message::ReplyChoice(
                        a.id.clone(),
                        opt.clone(),
                        a.generation,
                    )));
                }
                col = col.push(actions);
                col = col.push(
                    row().spacing(6)
                        .push(text_input("Reply…", &self.chat_reply).on_input(Message::ReplyTextChanged).width(Length::Fill))
                        .push(button::suggested("Send").on_press(Message::SendChatReply(a.id.clone()))),
                );
            }
            "chat" => {
                col = col.push(
                    row().spacing(6)
                        .push(text_input("Type explicit reply…", &self.chat_reply).on_input(Message::ReplyTextChanged).width(Length::Fill))
                        .push(button::suggested("Send reply").on_press(Message::SendChatReply(a.id.clone()))),
                );
                col = col.push(text::caption("Heuristic. Sends only your exact text after re-check."));
            }
            "form" => {
                for field in a.fields.iter().take(8) {
                    let key = field.key.clone();
                    let val = self.form_answers.get(&key).cloned().unwrap_or_default();
                    col = col.push(text::caption(field.title.clone()));
                    col = col.push(text_input(&field.title, &val).on_input(move |v| Message::ReplyFormChanged(key.clone(), v)));
                }
                col = col.push(button::suggested("Send answer").on_press(Message::SendForm(a.id.clone())));
            }
            _ => {}
        }
        col.into()
    }

    fn danger_section(&self) -> Element<'_, Message> {
        let rows: Vec<Row> = self
            .rows()
            .into_iter()
            .filter(|r| r.active_tools.iter().any(|t| t.dangerous))
            .collect();
        let mut col = column().spacing(6).push(text::title4(format!(
            "Dangerous work in flight ({})",
            rows.len()
        )));
        if rows.is_empty() {
            col = col.push(text::body("Nothing dangerous running."));
        }
        for r in rows.iter().take(8) {
            col = col.push(self.row_line(r, true));
        }
        container(col).padding(10).class(cosmic::theme::Container::Card).into()
    }

    fn sessions_section(&self) -> Element<'_, Message> {
        let rows = self.rows();
        let mut groups: BTreeMap<String, Vec<Row>> = BTreeMap::new();
        for r in rows.iter().cloned() {
            groups.entry(r.harness.clone()).or_default().push(r);
        }
        let mut col = column().spacing(8).push(text::title4(format!("Sessions ({})", rows.len())));
        if groups.is_empty() {
            col = col.push(text::body("No live sessions."));
        }
        for (harness, mut grows) in groups {
            grows.sort_by(|a, b| {
                b.last_activity
                    .partial_cmp(&a.last_activity)
                    .unwrap_or(std::cmp::Ordering::Equal)
            });
            let collapsed = self.collapsed.contains(&harness);
            let show_all = self.show_all.contains(&harness);
            let total = grows.len();
            let shown = if collapsed {
                0
            } else if show_all {
                total
            } else {
                total.min(3)
            };
            let hdr = row()
                .spacing(8)
                .align_y(Alignment::Center)
                .push(button::text(if collapsed { "▶" } else { "▼" }).on_press(Message::ToggleHarness(harness.clone())))
                .push(text::body(format!("{harness} ({total})")).width(Length::Fill));
            let hdr = if !collapsed && total > 3 {
                hdr.push(button::text(if show_all { "Show less" } else { "Show all" }).on_press(Message::ToggleShowAll(harness.clone())))
            } else {
                hdr
            };
            col = col.push(hdr);
            if collapsed {
                if let Some(r) = grows.first() {
                    col = col.push(self.row_line(r, false));
                }
            } else {
                for r in grows.iter().take(shown) {
                    col = col.push(self.row_line(r, false));
                    if self.settings.show_subagents && self.expanded_subagents.contains(&r.key) {
                        for sub in r.subagents.iter().take(6) {
                            col = col.push(
                                row().spacing(8).padding([0, 0, 0, 24])
                                    .push(text::caption(format!(
                                        "{} {}",
                                        if sub.state == "waiting" {
                                            "!"
                                        } else if sub.state == "busy" {
                                            "*"
                                        } else {
                                            "·"
                                        },
                                        sub.title
                                    )))
                                    .push(text::caption(age_text(sub.age)))
                                    .into(),
                            );
                        }
                    }
                }
            }
        }
        container(col).padding(10).class(cosmic::theme::Container::Card).into()
    }

    fn row_line(&self, r: &Row, show_harness: bool) -> Element<'_, Message> {
        let mark = match r.state.as_str() {
            "waiting" => "!",
            "busy" => "*",
            _ => "·",
        };
        let mut line = row()
            .spacing(8)
            .align_y(Alignment::Center)
            .push(text::body(mark))
            .push(
                button::text(if show_harness {
                    format!("[{}] {}", r.harness, r.title)
                } else {
                    r.title.clone()
                })
                .on_press(Message::SelectRow(r.key.clone()))
                .width(Length::Fill),
            )
            .push(text::caption(age_text(r.age)))
            .push(button::text("Focus").on_press(Message::FocusRow(r.key.clone())))
            .push(button::text("ⓘ").on_press(Message::SelectRow(r.key.clone())));
        if self.settings.show_subagents && !r.subagents.is_empty() {
            let expanded = self.expanded_subagents.contains(&r.key);
            line = line.push(button::text(if expanded {
                format!("▾ {}", r.subagents.len())
            } else {
                format!("▸ {}", r.subagents.len())
            }).on_press(Message::ToggleSubagents(r.key.clone())));
        }
        if self.acked.contains(&r.key) {
            line = line.push(text::caption("acked"));
        }
        line.into()
    }

    fn detail_section(&self) -> Element<'_, Message> {
        let mut col = column().spacing(6).push(text::title4("Detail"));
        let row = self.selected.as_ref().and_then(|k| {
            self.snapshot.as_ref()?.rows.iter().find(|r| &r.key == k).cloned()
        });
        if let Some(r) = row {
            col = col.push(text::body(r.title.clone()));
            if let Some(summary) = summary_line(&r) {
                col = col.push(text::caption(summary));
            }
            for (k, v) in [
                ("Harness", r.harness.clone()),
                ("Agent", r.agent.clone()),
                ("Kind", r.agent_kind.clone()),
                ("State", r.state.clone()),
                ("Age", age_text(r.age)),
                (
                    "Context",
                    r.context_tokens.map(|n| n.to_string()).unwrap_or_default(),
                ),
                ("CWD", r.cwd.clone()),
                ("Source", r.source.clone()),
                ("Key", r.key.clone()),
            ] {
                if !v.is_empty() {
                    col = col.push(text::caption(format!("{k}: {v}")));
                }
            }
            if !r.active_tools.is_empty() {
                col = col.push(text::caption("Active tools:"));
                for t in r.active_tools.iter().take(6) {
                    col = col.push(text::caption(format!(
                        "- {} {}{}",
                        t.name,
                        t.detail,
                        if t.dangerous { " [dangerous]" } else { "" }
                    )));
                }
            }
            let sid = r.session_id.clone().unwrap_or(r.key.clone());
            let json = serde_json::to_string_pretty(&r).unwrap_or_default();
            col = col.push(
                row().spacing(8)
                    .push(button::standard("Focus").on_press(Message::FocusRow(r.key.clone())))
                    .push(button::standard("Copy session ID").on_press(Message::CopyText(sid.clone())))
                    .push(button::standard("Copy JSON").on_press(Message::CopyText(json)))
                    .push(button::standard("Acknowledge locally").on_press(Message::AckRow(
                        r.key.clone(),
                        sid,
                        display_title(&r.title),
                    ))),
            );
        } else {
            col = col.push(text::body("Select a session to see details."));
        }
        container(col).padding(10).class(cosmic::theme::Container::Card).into()
    }
}
