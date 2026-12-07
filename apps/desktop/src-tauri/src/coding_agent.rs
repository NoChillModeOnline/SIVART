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

fn remember(replay: &mut Vec<u8>, data: &[u8]) {
    replay.extend_from_slice(data);
    if replay.len() > REPLAY_BYTES {
        let excess = replay.len() - REPLAY_BYTES;
        replay.drain(..excess);
    }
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

/// The fixed clients: id the page sends, program looked for on PATH. Nothing else is ever started.
const AGENTS: &[(&str, &str)] = &[("claude", "claude"), ("codex", "codex"), ("gemini", "agy")];

fn executable(agent: &str) -> Result<PathBuf, &'static str> {
    let (_, program) = AGENTS
        .iter()
        .find(|(id, _)| *id == agent)
        .ok_or("unknown_coding_agent")?;
    find(program, std::env::var_os("PATH").as_deref()).ok_or("coding_agent_not_installed")
}

/// A file named `program` in an absolute folder of `path`. It only looks; it never runs anything.
fn find(program: &str, path: Option<&std::ffi::OsStr>) -> Option<PathBuf> {
    let program = format!("{program}{}", std::env::consts::EXE_SUFFIX);
    path.iter()
        .flat_map(|path| std::env::split_paths(path))
        .filter(|dir| dir.is_absolute())
        .filter_map(|dir| dir.join(&program).canonicalize().ok())
        .find(|path| path.is_file())
}

#[derive(serde::Serialize)]
pub struct AgentStatus {
    id: &'static str,
    installed: bool,
}

/// Which of the fixed clients are on PATH, so the page can grey out the rest.
#[tauri::command]
pub fn list_coding_agents() -> Vec<AgentStatus> {
    let path = std::env::var_os("PATH");
    AGENTS
        .iter()
        .map(|(id, program)| AgentStatus {
            id,
            installed: find(program, path.as_deref()).is_some(),
        })
        .collect()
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
    fn find_only_looks_in_absolute_folders_for_a_file() {
        let dir = std::env::temp_dir().join(format!("sivart-find-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let name = format!("fakeagent{}", std::env::consts::EXE_SUFFIX);
        std::fs::write(dir.join(&name), b"never run").unwrap();
        std::fs::create_dir_all(dir.join(format!("diragent{}", std::env::consts::EXE_SUFFIX))).unwrap();
        let path = std::env::join_paths([dir.clone()]).unwrap();
        assert!(find("fakeagent", Some(&path)).is_some());
        assert!(find("missing", Some(&path)).is_none());
        assert!(find("diragent", Some(&path)).is_none()); // a folder is not a program
        assert!(find("fakeagent", None).is_none());
        let relative = std::env::join_paths(["."]).unwrap();
        assert!(find("fakeagent", Some(&relative)).is_none());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn replay_keeps_only_the_newest_bytes_within_the_cap() {
        let mut replay = Vec::new();
        remember(&mut replay, b"abc");
        assert_eq!(replay, b"abc");
        remember(&mut replay, &vec![b'x'; REPLAY_BYTES]);
        assert_eq!(replay.len(), REPLAY_BYTES);
        assert!(replay.iter().all(|byte| *byte == b'x'));
        remember(&mut replay, b"end");
        assert_eq!(replay.len(), REPLAY_BYTES);
        assert!(replay.ends_with(b"end"));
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
