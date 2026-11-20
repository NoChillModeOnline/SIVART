//! User-driven terminal for the fixed coding clients. The API never starts it.

use portable_pty::{native_pty_system, ChildKiller, CommandBuilder, MasterPty, PtySize};
use std::{
    io::{Read, Write},
    path::{Path, PathBuf},
    sync::{mpsc, Arc, Mutex},
};
use tauri::{ipc::Channel, State};

#[derive(Default)]
pub struct CodingAgent(Arc<Mutex<Option<Session>>>);

/// Output the terminal shows again after the page reloads.
const REPLAY_BYTES: usize = 256 * 1024;

/// Where terminal output goes. A page's `Channel` is one; tests use another.
trait Sink {
    /// `false` when the page behind it is gone.
    fn send(&self, bytes: Vec<u8>) -> bool;
}

impl Sink for Channel<Vec<u8>> {
    fn send(&self, bytes: Vec<u8>) -> bool {
        Channel::send(self, bytes).is_ok()
    }
}

/// The session's output, kept apart from any one page so a reload does not lose it.
struct Link<S: Sink> {
    page: Option<S>,
    replay: Vec<u8>,
}

impl<S: Sink> Link<S> {
    fn new(page: S) -> Self {
        Self {
            page: Some(page),
            replay: Vec::new(),
        }
    }

    /// Remember the bytes; pass them on if a page is attached, and let go of a page that has gone.
    fn push(&mut self, data: &[u8]) {
        remember(&mut self.replay, data);
        if self.page.as_ref().is_some_and(|page| !page.send(data.to_vec())) {
            self.page = None;
        }
    }

    /// Give a new page what is on screen so far, then everything after it.
    fn attach(&mut self, page: S) -> bool {
        if !self.replay.is_empty() && !page.send(self.replay.clone()) {
            return false;
        }
        self.page = Some(page);
        true
    }

    /// Tell the attached page the session has ended (an empty chunk, as the page expects).
    fn finish(&mut self) {
        if let Some(page) = self.page.take() {
            let _ = page.send(Vec::new());
        }
    }
}

/// Terminal modes a program sets once and then relies on: cursor keys, cursor visibility,
/// alternate screen, mouse reporting and bracketed paste.
const TRACKED_MODES: [u16; 12] = [1, 25, 47, 1000, 1002, 1003, 1005, 1006, 1015, 1047, 1049, 2004];

/// Room kept free for the mode sequences written back after a trim.
const MODE_ROOM: usize = 160;

/// The last on/off setting of each tracked mode in `bytes` (`ESC [ ? n ; n h` or `l`).
fn modes_set(bytes: &[u8]) -> Vec<(u16, bool)> {
    let mut found: Vec<(u16, bool)> = Vec::new();
    let mut at = 0;
    while at + 3 < bytes.len() {
        if bytes[at..at + 3] != *b"\x1b[?" {
            at += 1;
            continue;
        }
        let params = at + 3;
        let mut end = params;
        while end < bytes.len() && (bytes[end].is_ascii_digit() || bytes[end] == b';') {
            end += 1;
        }
        if end < bytes.len() && (bytes[end] == b'h' || bytes[end] == b'l') {
            let on = bytes[end] == b'h';
            for number in bytes[params..end].split(|byte| *byte == b';') {
                let mode = std::str::from_utf8(number).ok().and_then(|text| text.parse::<u16>().ok());
                if let Some(mode) = mode.filter(|mode| TRACKED_MODES.contains(mode)) {
                    found.retain(|(known, _)| *known != mode);
                    found.push((mode, on));
                }
            }
        }
        at = end.max(at + 1);
    }
    found
}

/// Keep the newest bytes. What a trim drops may have switched modes on, so those are set again
/// at the front, and the cut moves to the next line or escape so no sequence or character is split.
fn remember(replay: &mut Vec<u8>, data: &[u8]) {
    replay.extend_from_slice(data);
    if replay.len() <= REPLAY_BYTES {
        return;
    }
    let start = replay.len() - REPLAY_BYTES + MODE_ROOM;
    let limit = replay.len().min(start + 256);
    let mut cut = start;
    while cut < limit && replay[cut] != 0x1b && replay[cut - 1] != b'\n' {
        cut += 1;
    }
    if cut == limit {
        cut = start; // no boundary nearby (binary-like output): cut where the cap says
    }
    let mut restored = Vec::new();
    for (mode, on) in modes_set(&replay[..cut]) {
        if on || mode == 25 {
            restored.extend_from_slice(format!("\x1b[?{mode}{}", if on { 'h' } else { 'l' }).as_bytes());
        }
    }
    replay.splice(..cut, restored);
}

struct Session {
    killer: Option<Box<dyn ChildKiller + Send + Sync>>,
    identity: Arc<()>,
    input: mpsc::SyncSender<String>,
    master: Box<dyn MasterPty + Send>,
    link: Arc<Mutex<Link<Channel<Vec<u8>>>>>,
    agent: String,
    path: String,
}

#[derive(serde::Serialize)]
pub struct Attached {
    agent: String,
    path: String,
}

impl Drop for Session {
    fn drop(&mut self) {
        if let Some(killer) = self.killer.as_mut() {
            let _ = killer.kill();
        }
    }
}

fn executable(agent: &str) -> Result<PathBuf, &'static str> {
    let program = match agent {
        "claude" => "claude",
        "codex" => "codex",
        "gemini" => "agy",
        _ => return Err("unknown_coding_agent"),
    };
    let program = format!("{program}{}", std::env::consts::EXE_SUFFIX);
    std::env::var_os("PATH")
        .iter()
        .flat_map(|path| std::env::split_paths(path))
        .filter(|dir| dir.is_absolute())
        .filter_map(|dir| dir.join(&program).canonicalize().ok())
        .find(|path| path.is_file())
        .ok_or("coding_agent_not_installed")
}

fn working_directory(path: &str, roots: &[PathBuf]) -> Result<PathBuf, &'static str> {
    let folder = Path::new(path)
        .canonicalize()
        .map_err(|_| "path_unreadable")?;
    if !folder.is_dir() || !roots.iter().any(|root| folder.starts_with(root)) {
        return Err("path_denied");
    }
    Ok(folder)
}

fn size(cols: u16, rows: u16) -> PtySize {
    PtySize {
        cols: cols.clamp(2, 500),
        rows: rows.clamp(2, 300),
        pixel_width: 0,
        pixel_height: 0,
    }
}

impl CodingAgent {
    pub fn stop(&self) {
        if let Ok(mut slot) = self.0.lock() {
            slot.take();
        }
    }
}

#[tauri::command]
pub async fn start_coding_agent(
    state: State<'_, CodingAgent>,
    agent: String,
    path: String,
    cols: u16,
    rows: u16,
    output: Channel<Vec<u8>>,
) -> Result<(), &'static str> {
    let executable = executable(&agent)?;
    let cwd = working_directory(&path, &crate::context::approved_roots())?;
    let mut slot = state.0.lock().map_err(|_| "terminal_unavailable")?;
    if slot.is_some() {
        return Err("terminal_already_running");
    }

    let pty = native_pty_system()
        .openpty(size(cols, rows))
        .map_err(|_| "terminal_unavailable")?;
    let mut reader = pty
        .master
        .try_clone_reader()
        .map_err(|_| "terminal_unavailable")?;
    let mut writer = pty
        .master
        .take_writer()
        .map_err(|_| "terminal_unavailable")?;
    let (input, pending) = mpsc::sync_channel::<String>(64);
    let mut command = CommandBuilder::new(executable);
    command.cwd(&cwd);
    for key in [
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "PERPLEXITY_API_KEY",
        "OWNER_API_TOKEN",
        "DATABASE_URL",
        "MIGRATION_DATABASE_URL",
        "ENCRYPTION_MASTER_KEY",
    ] {
        command.env_remove(key);
    }
    let mut child = pty
        .slave
        .spawn_command(command)
        .map_err(|_| "terminal_start_failed")?;
    drop(pty.slave);
    let identity = Arc::new(());
    let slot_ref = Arc::clone(&state.0);
    let link = Arc::new(Mutex::new(Link::new(output)));
    let reader_link = Arc::clone(&link);
    *slot = Some(Session {
        killer: Some(child.clone_killer()),
        identity: Arc::clone(&identity),
        input,
        master: pty.master,
        link,
        agent,
        path: cwd.display().to_string(),
    });
    drop(slot);

    std::thread::spawn(move || {
        let _ = child.wait();
        if let Ok(mut slot) = slot_ref.lock() {
            if slot
                .as_ref()
                .is_some_and(|session| Arc::ptr_eq(&session.identity, &identity))
            {
                if let Some(mut session) = slot.take() {
                    session.killer = None;
                }
            }
        }
    });
    std::thread::spawn(move || {
        for data in pending {
            if writer.write_all(data.as_bytes()).is_err() {
                break;
            }
        }
    });
    std::thread::spawn(move || {
        let mut buffer = [0; 8192];
        // Keep reading even when no page is attached, so the program never blocks on a full pipe.
        while let Ok(n) = reader.read(&mut buffer) {
            let Ok(mut link) = reader_link.lock() else { break };
            if n == 0 {
                break;
            }
            link.push(&buffer[..n]);
        }
        if let Ok(mut link) = reader_link.lock() {
            link.finish();
        }
    });
    Ok(())
}

/// A reloaded page takes the running session back: it gets what was on screen, then live output.
#[tauri::command]
pub async fn attach_coding_agent(
    state: State<'_, CodingAgent>,
    output: Channel<Vec<u8>>,
) -> Result<Attached, &'static str> {
    let slot = state.0.lock().map_err(|_| "terminal_unavailable")?;
    let session = slot.as_ref().ok_or("terminal_not_running")?;
    let mut link = session.link.lock().map_err(|_| "terminal_unavailable")?;
    if !link.attach(output) {
        return Err("terminal_unavailable");
    }
    Ok(Attached {
        agent: session.agent.clone(),
        path: session.path.clone(),
    })
}

#[tauri::command]
pub async fn write_coding_agent(
    state: State<'_, CodingAgent>,
    input: String,
) -> Result<(), &'static str> {
    if input.len() > 65_536 {
        return Err("terminal_input_too_large");
    }
    let slot = state.0.lock().map_err(|_| "terminal_unavailable")?;
    let session = slot.as_ref().ok_or("terminal_not_running")?;
    session.input.try_send(input).map_err(|error| match error {
        mpsc::TrySendError::Full(_) => "terminal_input_busy",
        mpsc::TrySendError::Disconnected(_) => "terminal_not_running",
    })
}

#[tauri::command]
pub async fn resize_coding_agent(
    state: State<'_, CodingAgent>,
    cols: u16,
    rows: u16,
) -> Result<(), &'static str> {
    let slot = state.0.lock().map_err(|_| "terminal_unavailable")?;
    let session = slot.as_ref().ok_or("terminal_not_running")?;
    session
        .master
        .resize(size(cols, rows))
        .map_err(|_| "terminal_unavailable")
}

#[tauri::command]
pub fn stop_coding_agent(state: State<'_, CodingAgent>) {
    state.stop();
}

#[tauri::command]
pub fn open_perplexity() -> Result<(), &'static str> {
    open::that("https://www.perplexity.ai/").map_err(|_| "research_browser_unavailable")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_other_commands_and_unapproved_working_directories() {
        assert_eq!(executable("powershell"), Err("unknown_coding_agent"));
        let folder = std::env::current_dir().unwrap();
        let path = folder.to_str().unwrap();
        assert_eq!(working_directory(path, &[]), Err("path_denied"));
        let canonical = folder.canonicalize().unwrap();
        assert_eq!(working_directory(path, &[canonical.clone()]), Ok(canonical));
    }

    #[test]
    fn replay_keeps_only_the_newest_bytes_within_the_cap() {
        let mut replay = Vec::new();
        remember(&mut replay, b"abc");
        assert_eq!(replay, b"abc");
        remember(&mut replay, &vec![b'x'; REPLAY_BYTES]);
        assert!(replay.len() <= REPLAY_BYTES);
        assert!(replay.iter().all(|byte| *byte == b'x'));
        remember(&mut replay, b"end");
        assert!(replay.len() <= REPLAY_BYTES);
        assert!(replay.ends_with(b"end"));
    }

    #[test]
    fn a_trim_writes_back_the_modes_it_dropped() {
        let mut replay = Vec::new();
        remember(&mut replay, b"\x1b[?1049h\x1b[?2004h\x1b[?25l\x1b[?1h\x1b[?1l");
        for _ in 0..(REPLAY_BYTES / 16) {
            remember(&mut replay, b"a line of terminal output here\r\n");
        }
        assert!(replay.len() <= REPLAY_BYTES);
        let text = String::from_utf8_lossy(&replay);
        for kept in ["\x1b[?1049h", "\x1b[?2004h", "\x1b[?25l"] {
            assert!(text.contains(kept), "{kept:?}");
        }
        assert!(!text.contains("\x1b[?1h"), "a mode switched off again stays off: {:?}", &text[..60]);
        assert!(text.contains("a line of terminal output here"));
    }

    #[test]
    fn a_trim_does_not_start_inside_an_escape_sequence() {
        let mut replay = Vec::new();
        let line = b"\x1b[38;5;196mred text on a long line of output\x1b[0m\r\n";
        for _ in 0..(REPLAY_BYTES / line.len() + 8) {
            remember(&mut replay, line);
        }
        assert!(replay.starts_with(b"\x1b["), "the kept output begins at a whole sequence");
        assert!(replay.starts_with(b"\x1b[0m") || replay.starts_with(b"\x1b[38;5;196m"));
    }

    struct Probe(Arc<Mutex<Vec<Vec<u8>>>>, bool);

    impl Sink for Probe {
        fn send(&self, bytes: Vec<u8>) -> bool {
            self.0.lock().unwrap().push(bytes);
            self.1
        }
    }

    #[test]
    fn a_page_that_attaches_gets_the_replay_then_live_output() {
        let seen = Arc::new(Mutex::new(Vec::new()));
        let mut link = Link::new(Probe(Arc::new(Mutex::new(Vec::new())), false));
        link.push(b"before reload");
        assert!(link.page.is_none(), "a page that refuses output is dropped");
        assert!(link.attach(Probe(Arc::clone(&seen), true)));
        link.push(b"after");
        link.finish();
        assert_eq!(
            *seen.lock().unwrap(),
            vec![b"before reload".to_vec(), b"after".to_vec(), Vec::new()]
        );
        assert_eq!(link.replay, b"before reloadafter");
    }

    #[test]
    fn output_is_still_remembered_while_no_page_is_attached() {
        let mut link = Link::new(Probe(Arc::new(Mutex::new(Vec::new())), false));
        link.push(b"one");
        link.push(b"two");
        assert_eq!(link.replay, b"onetwo");
    }

    #[test]
    fn a_page_that_cannot_take_the_replay_is_not_attached() {
        let mut link = Link::new(Probe(Arc::new(Mutex::new(Vec::new())), false));
        link.push(b"x");
        assert!(!link.attach(Probe(Arc::new(Mutex::new(Vec::new())), false)));
        assert!(link.page.is_none());
    }
}
