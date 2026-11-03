//! Tray status: the icon gets a coloured dot (amber running, violet needs approval, crimson failed)
//! and a matching tooltip, so state is visible while the window is hidden.

use tauri::image::Image;
use tauri::AppHandle;

pub const TRAY_ID: &str = "main";

/// (dot colour, tooltip) for a status, or None for an unknown status.
pub fn status_look(state: &str) -> Option<(Option<[u8; 3]>, &'static str)> {
    match state {
        "idle" => Some((None, "SIVART OS")),
        "running" => Some((Some([0xf5, 0x9e, 0x0b]), "SIVART OS: run in progress")),
        "approval" => Some((Some([0x8b, 0x5c, 0xf6]), "SIVART OS: approval needed")),
        "failed" => Some((Some([0xef, 0x44, 0x44]), "SIVART OS: a run failed")),
        _ => None,
    }
}

/// Paint a filled dot with a dark rim in the bottom-right of an RGBA image.
pub fn overlay_dot(rgba: &mut [u8], width: u32, height: u32, color: [u8; 3]) {
    let (w, h) = (width as f32, height as f32);
    let (cx, cy, r) = (w * 0.72, h * 0.72, w.min(h) * 0.26);
    for y in 0..height {
        for x in 0..width {
            let d = ((x as f32 + 0.5 - cx).powi(2) + (y as f32 + 0.5 - cy).powi(2)).sqrt();
            let i = ((y * width + x) * 4) as usize;
            let Some(px) = rgba.get_mut(i..i + 4) else { continue };
            if d <= r {
                px.copy_from_slice(&[color[0], color[1], color[2], 255]);
            } else if d <= r + 1.5 {
                px.copy_from_slice(&[9, 9, 11, 255]);
            }
        }
    }
}

#[tauri::command]
pub fn set_tray_status(app: AppHandle, state: String) -> Result<(), String> {
    let (dot, tooltip) = status_look(&state).ok_or_else(|| "invalid_state".to_string())?;
    let Some(tray) = app.tray_by_id(TRAY_ID) else { return Ok(()) };
    let Some(base) = app.default_window_icon() else { return Ok(()) };
    let mut rgba = base.rgba().to_vec();
    if let Some(color) = dot {
        overlay_dot(&mut rgba, base.width(), base.height(), color);
    }
    tray.set_icon(Some(Image::new_owned(rgba, base.width(), base.height())))
        .map_err(|_| "tray_failed".to_string())?;
    tray.set_tooltip(Some(tooltip)).map_err(|_| "tray_failed".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dot_is_drawn_bottom_right_and_leaves_the_rest_alone() {
        let (w, h) = (32u32, 32u32);
        let mut img = vec![7u8; (w * h * 4) as usize];
        overlay_dot(&mut img, w, h, [1, 2, 3]);
        let at = |x: u32, y: u32| img[((y * w + x) * 4) as usize..][..4].to_vec();
        assert_eq!(at(23, 23), vec![1, 2, 3, 255]);
        assert_eq!(at(1, 1), vec![7, 7, 7, 7]);
    }

    #[test]
    fn dot_tolerates_a_short_buffer() {
        let mut img = vec![0u8; 8];
        overlay_dot(&mut img, 32, 32, [1, 2, 3]); // must not panic
    }

    #[test]
    fn only_known_statuses_have_a_look() {
        assert!(status_look("idle").is_some_and(|(dot, _)| dot.is_none()));
        assert!(status_look("failed").is_some_and(|(dot, _)| dot.is_some()));
        assert!(status_look("<script>").is_none());
    }
}
