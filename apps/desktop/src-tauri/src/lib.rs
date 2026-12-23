//! SIVART OS desktop shell. A thin client of the local SIVART API: every start, cancel and
//! approval goes through the API's policy layer. The user can start a fixed coding client in a PTY.

mod api;
mod coding_agent;
mod context;
mod envfile;
mod model;
mod poll;
mod stats;
mod tray;

use api::Api;
use model::{AgentHandle, AgentTask, ContextManifest, RunReport};
use std::sync::{Arc, Mutex};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Manager, State};
use tauri_plugin_global_shortcut::GlobalShortcutExt;

#[derive(Default)]
struct AppState {
    api: Mutex<Option<Arc<Api>>>,
    pollers: Mutex<Vec<tauri::async_runtime::JoinHandle<()>>>,
}

impl AppState {
    fn api(&self) -> Result<Arc<Api>, String> {
        self.api
            .lock()
            .map_err(|_| "state_poisoned".to_string())?
            .clone()
            .ok_or_else(|| "not_connected".to_string())
    }
}

/// Sign in with `token`, keep only the session cookie (in memory) and start the pollers. The token
/// is not stored or logged; the caller drops it.
async fn establish(app: AppHandle, state: &AppState, token: &str) -> Result<(), String> {
    let base = envfile::api_target().base.ok_or("base_not_loopback_http")?;
    let client = Arc::new(Api::new(&base)?);
    client.login(token).await?;
    let handles = poll::spawn_all(app, client.clone());
    *state.api.lock().map_err(|_| "state_poisoned".to_string())? = Some(client);
    let mut pollers = state.pollers.lock().map_err(|_| "state_poisoned".to_string())?;
    pollers.drain(..).for_each(|h| h.abort());
    *pollers = handles;
    Ok(())
}

/// Send a pasted owner token once.
#[tauri::command]
async fn connect(app: AppHandle, state: State<'_, AppState>, token: String) -> Result<(), String> {
    establish(app, state.inner(), &token).await
}

/// Whether the repo's `.env` offers a token, and which file. Never the token itself.
#[tauri::command]
fn env_status() -> envfile::EnvStatus {
    envfile::status()
}

/// Sign in with `OWNER_API_TOKEN` read from the repo's `.env`. The token is read here, used once and
/// dropped; it never reaches the web view. Failures are short reason codes.
#[tauri::command]
async fn connect_from_env(app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    let token = envfile::token().map_err(str::to_string)?;
    establish(app, state.inner(), &token).await
}

/// Start a registered skill. The API validates the skill and its input.
#[tauri::command]
async fn spawn_subagent(state: State<'_, AppState>, task_spec: AgentTask) -> Result<AgentHandle, String> {
    let run = state.api()?.create_run(&task_spec.skill_id, &task_spec.input).await?;
    let text = |k: &str| run.get(k).and_then(|v| v.as_str()).map(str::to_string);
    match (text("id"), text("status")) {
        (Some(run_id), Some(status)) => Ok(AgentHandle { run_id, status }),
        _ => Err("bad_response".into()),
    }
}

/// Turn one push-to-talk recording into text through the API's local speech-to-text route. The web
/// view sends the raw audio bytes with an `audio/...` Content-Type. The returned text is untrusted
/// input like anything typed; it starts nothing.
#[tauri::command]
async fn transcribe_audio(
    state: State<'_, AppState>,
    request: tauri::ipc::Request<'_>,
) -> Result<String, String> {
    let tauri::ipc::InvokeBody::Raw(audio) = request.body() else {
        return Err("audio_invalid".into());
    };
    let media_type = request
        .headers()
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    state.api()?.transcribe(audio.clone(), media_type).await
}

/// Turn report text into WAV audio through the API's local speech server, for the Speak button. The
/// audio goes back to the web view as raw bytes; the text is only spoken, never acted on.
#[tauri::command]
async fn speak_text(
    state: State<'_, AppState>,
    text: String,
) -> Result<tauri::ipc::Response, String> {
    state.api()?.speak(&text).await.map(tauri::ipc::Response::new)
}

/// Cancel every active run through the API. There are no local child processes to freeze.
#[tauri::command]
async fn halt_all_agents(state: State<'_, AppState>) -> Result<(), String> {
    state.api()?.stop_all().await
}

/// Emergency halt: cancel every run, end all sessions server-side, drop the local client and
/// stop the pollers. Local teardown happens even if the server cannot be reached.
#[tauri::command]
async fn emergency_halt(state: State<'_, AppState>) -> Result<(), String> {
    let api = state.api.lock().map_err(|_| "state_poisoned".to_string())?.take();
    state
        .pollers
        .lock()
        .map_err(|_| "state_poisoned".to_string())?
        .drain(..)
        .for_each(|h| h.abort());
    // With no session nothing was told: say so, so the owner is warned.
    let Some(api) = api else { return Err("not_connected".into()) };
    let stopped = api.stop_all().await;
    let _ = api.logout().await; // best effort: the client is dropped either way
    stopped
}

/// Drop the local connection and stop the pollers, without touching runs or the server session.
/// Used when the session has already ended, so polling on would only collect 401s.
#[tauri::command]
fn disconnect(state: State<'_, AppState>) -> Result<(), String> {
    state.api.lock().map_err(|_| "state_poisoned".to_string())?.take();
    state
        .pollers
        .lock()
        .map_err(|_| "state_poisoned".to_string())?
        .drain(..)
        .for_each(|h| h.abort());
    Ok(())
}

/// The folders the API lets skills read (its REPO_ROOTS), so the UI can offer real ones.
#[tauri::command]
async fn api_roots(state: State<'_, AppState>) -> Result<Vec<String>, String> {
    let body = state.api()?.get_json("/roots").await?;
    Ok(body
        .get("roots")
        .and_then(|r| r.as_array())
        .map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect())
        .unwrap_or_default())
}

const MAX_REPORT_BYTES: usize = 200_000;

/// The finished run's text report (first text artifact), capped. Shown as plain text only.
#[tauri::command]
async fn run_report(state: State<'_, AppState>, run_id: String) -> Result<RunReport, String> {
    if !api::is_id(&run_id) {
        return Err("invalid_id".into());
    }
    let api = state.api()?;
    let detail = api.get_json(&format!("/runs/{run_id}")).await?;
    let Some(artifact) = poll::first_text_artifact(&detail) else {
        return Ok(RunReport { text: None, truncated: false });
    };
    if !api::is_id(&artifact) {
        return Err("bad_response".into());
    }
    let (text, truncated) = api.get_text(&format!("/artifacts/{artifact}"), MAX_REPORT_BYTES).await?;
    Ok(RunReport { text: Some(text), truncated })
}

/// The folders the desktop may read (SIVART_APPROVED_ROOTS), so the UI can default to a real one.
#[tauri::command]
fn approved_roots() -> Vec<String> {
    context::approved_roots().iter().map(|p| p.display().to_string()).collect()
}

#[tauri::command]
fn read_project_context(path: String) -> Result<ContextManifest, String> {
    context::read_context(&path, &context::approved_roots(), &context::context_names())
}

/// Always refused. A patch is a write, and writes reach disk only as an approved run through the
/// API's ActionGate, never from the UI process.
#[tauri::command]
fn apply_file_patch(patch: String) -> Result<bool, String> {
    refuse_patch(&patch)
}

fn refuse_patch(_patch: &str) -> Result<bool, String> {
    Err("denied_use_approved_run".into())
}

#[tauri::command]
async fn decide_approval(state: State<'_, AppState>, id: String, approve: bool) -> Result<(), String> {
    state.api()?.decide(&id, approve).await
}

// --- Integrations: read and manage calendar accounts through the owner API. There is deliberately
// no sign-in command here: connecting an Outlook or Google account happens in the web app, so this
// process never opens a provider's address or any other program. ---

#[tauri::command]
async fn list_local_models(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    state.api()?.local_models().await
}

#[tauri::command]
async fn choose_local_model(
    state: State<'_, AppState>,
    runtime: String,
    model: String,
    stage: Option<String>,
) -> Result<serde_json::Value, String> {
    state.api()?.choose_model(&runtime, &model, stage.as_deref()).await
}

#[tauri::command]
async fn clear_local_model(
    state: State<'_, AppState>,
    stage: Option<String>,
) -> Result<serde_json::Value, String> {
    state.api()?.clear_model(stage.as_deref()).await
}

#[tauri::command]
async fn integrations_status(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    state.api()?.integrations_status().await
}

#[tauri::command]
async fn calendar_accounts(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    state.api()?.calendar_accounts().await
}

#[tauri::command]
async fn calendar_list(state: State<'_, AppState>, account_id: String) -> Result<serde_json::Value, String> {
    state.api()?.calendar_list(&account_id).await
}

#[tauri::command]
async fn work_orders(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    state.api()?.work_orders().await
}

#[tauri::command]
async fn work_order(state: State<'_, AppState>, id: String) -> Result<serde_json::Value, String> {
    state.api()?.work_order(&id).await
}

#[tauri::command]
async fn work_order_action(
    state: State<'_, AppState>,
    id: String,
    action: String,
) -> Result<serde_json::Value, String> {
    state.api()?.work_order_action(&id, &action).await
}

#[tauri::command]
async fn calendar_month(
    state: State<'_, AppState>,
    month: String,
    account_id: String,
) -> Result<serde_json::Value, String> {
    state.api()?.calendar_month(&month, &account_id).await
}

#[tauri::command]
async fn set_calendar_enabled(
    state: State<'_, AppState>,
    account_id: String,
    calendar_id: String,
    enabled: bool,
) -> Result<serde_json::Value, String> {
    state.api()?.set_calendar_enabled(&account_id, &calendar_id, enabled).await
}

#[tauri::command]
async fn refresh_calendar_account(
    state: State<'_, AppState>,
    account_id: String,
    month: String,
    idempotency_key: String,
) -> Result<serde_json::Value, String> {
    state.api()?.refresh_account(&account_id, &month, &idempotency_key).await
}

#[tauri::command]
async fn remove_calendar_account(
    state: State<'_, AppState>,
    account_id: String,
) -> Result<serde_json::Value, String> {
    state.api()?.remove_account(&account_id).await
}

#[tauri::command]
async fn create_demo_account(
    state: State<'_, AppState>,
    label: String,
    idempotency_key: String,
) -> Result<serde_json::Value, String> {
    state.api()?.create_demo_account(&label, &idempotency_key).await
}

/// The API address the desktop is connected to, so the UI can say where the web app lives.
#[tauri::command]
fn api_base_url(state: State<'_, AppState>) -> Result<String, String> {
    Ok(state.api()?.base().to_string())
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn build_tray(app: &tauri::App) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "Show SIVART", true, None::<&str>)?;
    let halt = MenuItem::with_id(app, "halt", "Halt all agents", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &halt, &quit])?;
    let mut tray = TrayIconBuilder::with_id(tray::TRAY_ID)
        .menu(&menu)
        .tooltip("SIVART OS")
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => show_main(app),
            "halt" => {
                let api = app.state::<AppState>().api();
                if let Ok(api) = api {
                    tauri::async_runtime::spawn(async move {
                        let _ = api.stop_all().await;
                    });
                }
            }
            "quit" => app.exit(0),
            _ => {}
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

pub fn run() {
    tauri::Builder::default()
        .manage(AppState::default())
        .manage(coding_agent::CodingAgent::default())
        .on_window_event(|window, event| {
            if matches!(event, tauri::WindowEvent::Destroyed) && window.label() == "main" {
                window.state::<coding_agent::CodingAgent>().stop();
            }
        })
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state() == tauri_plugin_global_shortcut::ShortcutState::Pressed {
                        show_main(app);
                    }
                })
                .build(),
        )
        .setup(|app| {
            build_tray(app)?;
            stats::spawn(app.handle().clone());
            // Another app may already own this shortcut; that must not stop us starting.
            let _ = app.global_shortcut().register("CommandOrControl+Shift+Space");
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            connect,
            env_status,
            connect_from_env,
            spawn_subagent,
            transcribe_audio,
            speak_text,
            halt_all_agents,
            emergency_halt,
            disconnect,
            tray::set_tray_status,
            api_roots,
            run_report,
            approved_roots,
            read_project_context,
            apply_file_patch,
            decide_approval,
            integrations_status,
            list_local_models,
            choose_local_model,
            clear_local_model,
            calendar_accounts,
            calendar_list,
            calendar_month,
            work_orders,
            work_order,
            work_order_action,
            set_calendar_enabled,
            refresh_calendar_account,
            remove_calendar_account,
            create_demo_account,
            coding_agent::list_coding_agents,
            coding_agent::start_coding_agent,
            coding_agent::attach_coding_agent,
            coding_agent::write_coding_agent,
            coding_agent::resize_coding_agent,
            coding_agent::stop_coding_agent,
            coding_agent::open_perplexity,
            api_base_url
        ])
        .run(tauri::generate_context!())
        .expect("error while running SIVART desktop");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn patches_are_always_refused() {
        for patch in ["", "--- a/x\n+++ b/x\n", "rm -rf /"] {
            assert_eq!(refuse_patch(patch), Err("denied_use_approved_run".to_string()));
        }
    }
}
