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

struct Session {
    killer: Option<Box<dyn ChildKiller + Send + Sync>>,
    identity: Arc<()>,
    input: mpsc::SyncSender<String>,
    master: Box<dyn MasterPty + Send>,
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
    command.cwd(cwd);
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
    *slot = Some(Session {
        killer: Some(child.clone_killer()),
        identity: Arc::clone(&identity),
        input,
        master: pty.master,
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
        while let Ok(n) = reader.read(&mut buffer) {
            if n == 0 || output.send(buffer[..n].to_vec()).is_err() {
                break;
            }
        }
        let _ = output.send(Vec::new());
    });
    Ok(())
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
}
