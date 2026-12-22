import { Box } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import {
  AmbientLight,
  BufferAttribute,
  BufferGeometry,
  Color,
  DirectionalLight,
  Group,
  IcosahedronGeometry,
  Line,
  LineBasicMaterial,
  Material,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  PerspectiveCamera,
  Points,
  PointsMaterial,
  Scene,
  TorusGeometry,
  Vector3,
  WebGLRenderer,
} from "three";
import {
  edgeActive, packetPhase, packetPosition, pulseScale, stagePositions, statusLook, type Look,
} from "../../lib/pipeline3d";
import { isIdle } from "../../lib/idle";
import {
  allowed, effectiveEffects, osReducedMotion, powerPreference, renderBudget, usePerfStore,
} from "../../lib/perf";
import { STAGES, type NodeStatus } from "../../lib/types";
import { usePipelineStore } from "../../store/usePipelineStore";
import { EmptyState } from "../ui/empty-state";

const STAGE_VARS = ["--c-scanner", "--c-planner", "--c-worker", "--c-auditor"] as const;
const PACKETS = 3;
const IDLE_FRAME_MS = 100;

const css = (name: string, fallback: string): string =>
  getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;

const readStatuses = (): NodeStatus[] => {
  const nodes = usePipelineStore.getState().nodes;
  return STAGES.map((stage) => nodes.find((n) => n.id === stage.toLowerCase())?.data.status ?? "idle");
};

/**
 * The pipeline as a 3D scene: four glowing stage solids down a curving column, joined by edges that
 * carry packets while data flows. Pointer moves swing the whole scene. It reads the same store as the
 * 2D view and mutates materials directly, so React never re-renders per frame. Honours reduced
 * motion (one still frame, redrawn on change), pauses when hidden, and frees every GPU object on unmount.
 */
export default function Pipeline3D() {
  const host = useRef<HTMLDivElement>(null);
  const labels = useRef<(HTMLDivElement | null)[]>([]);
  // One string, so the labels re-render only when a stage's model changes. Node order is STAGES order.
  const models = usePipelineStore((s) => s.nodes.map((n) => n.data.model ?? "").join("\n")).split("\n");
  const [unsupported, setUnsupported] = useState(false);
  // Changing either rebuilds the scene (a new GPU preference needs a new context).
  const gpu = usePerfStore((s) => s.gpu);
  const level = usePerfStore((s) => effectiveEffects(s.effects, s.autoBattery, s.onBattery));

  useEffect(() => {
    const el = host.current;
    if (el === null) return;

    let renderer: WebGLRenderer;
    try {
      renderer = new WebGLRenderer({ antialias: true, alpha: true, powerPreference: powerPreference(gpu) });
    } catch {
      setUnsupported(true); // no WebGL here: the 2D view is still available
      return;
    }
    // Still frame (redrawn on change) when motion is off, whether by the OS or by the effects level.
    const reduced = !allowed("status", level, osReducedMotion());

    const budget = renderBudget(level);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, budget.maxPixelRatio));
    renderer.setClearColor(0x000000, 0);
    renderer.domElement.style.cssText = "display:block;width:100%;height:100%";
    renderer.domElement.setAttribute("aria-hidden", "true");
    el.prepend(renderer.domElement);

    const scene = new Scene();
    const camera = new PerspectiveCamera(38, 1, 0.1, 50);
    camera.position.set(0, 0.2, 7.8);
    scene.add(new AmbientLight(0xffffff, 0.6));
    const key = new DirectionalLight(0xffffff, 1.5);
    key.position.set(3, 4, 5);
    scene.add(key);
    const world = new Group();
    scene.add(world);

    const positions = stagePositions(STAGES.length).map((p) => new Vector3(p.x, p.y, p.z));
    const stageColour = (i: number) => new Color(css(STAGE_VARS[i] ?? "--c-scanner", "#06b6d4"));
    const toneColour = (tone: Look["tone"], i: number): Color =>
      tone === "fault" ? new Color(css("--c-fault", "#ef4444")) : tone === "planner" ? new Color(css("--c-planner", "#8b5cf6")) : stageColour(i);

    // --- stages
    const stages = STAGES.map((_, i) => {
      const colour = stageColour(i);
      const group = new Group();
      group.position.copy(positions[i] ?? new Vector3());
      const coreMat = new MeshStandardMaterial({ color: colour, emissive: colour, emissiveIntensity: 0.1, metalness: 0.35, roughness: 0.3, flatShading: true });
      const shellMat = new MeshBasicMaterial({ color: colour, wireframe: true, transparent: true, opacity: 0.3 });
      const ringMat = new MeshBasicMaterial({ color: colour, transparent: true, opacity: 0.4 });
      const core = new Mesh(new IcosahedronGeometry(0.42, 1), coreMat);
      const shell = new Mesh(new IcosahedronGeometry(0.66, 1), shellMat);
      const ring = new Mesh(new TorusGeometry(0.9, 0.012, 8, 72), ringMat);
      ring.rotation.x = Math.PI / 2.4;
      group.add(core, shell, ring);
      world.add(group);
      return { group, core, shell, ring, coreMat, shellMat, ringMat };
    });

    // --- edges and their packets
    const edges = positions.slice(0, -1).map((a, i) => {
      const b = positions[i + 1] ?? a;
      const lineMat = new LineBasicMaterial({ color: stageColour(i), transparent: true, opacity: 0.22 });
      const line = new Line(new BufferGeometry().setFromPoints([a, b]), lineMat);
      const packetMat = new PointsMaterial({ color: stageColour(i), size: 0.12, transparent: true, opacity: 0.95, depthWrite: false });
      const packetGeo = new BufferGeometry();
      const attr = new BufferAttribute(new Float32Array(PACKETS * 3), 3);
      packetGeo.setAttribute("position", attr);
      const points = new Points(packetGeo, packetMat);
      points.frustumCulled = false; // positions change every frame; skip the stale bounding sphere
      points.visible = false;
      world.add(line, points);
      return { a, b, lineMat, packetMat, attr, points };
    });

    let statuses = readStatuses();
    let w = 1;
    let h = 1;
    let px = 0;
    let py = 0;
    let yaw = 0;
    let pitch = 0.12;
    let raf = 0;
    let last = performance.now();
    let lastDraw = 0;
    const tmp = new Vector3();
    const labelText: string[] = [];

    const resize = () => {
      w = Math.max(1, el.clientWidth);
      h = Math.max(1, el.clientHeight);
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };

    const draw = (now: number, dt: number) => {
      const t = now / 1000;
      if (!reduced) {
        yaw += ((px * 0.55 + Math.sin(t * 0.25) * 0.18) - yaw) * Math.min(1, dt * 4);
        pitch += ((0.12 + py * 0.16) - pitch) * Math.min(1, dt * 4);
      }
      world.rotation.y = yaw;
      world.rotation.x = pitch;

      stages.forEach((s, i) => {
        const status = statuses[i] ?? "idle";
        const look = statusLook(status);
        const colour = toneColour(look.tone, i);
        const pulse = pulseScale(look, t);
        s.coreMat.color.copy(colour);
        s.coreMat.emissive.copy(colour);
        s.coreMat.emissiveIntensity = look.emissive * (0.85 + 0.15 * pulse);
        s.shellMat.color.copy(colour);
        s.shellMat.opacity = look.opacity * 0.45;
        s.ringMat.color.copy(colour);
        s.ringMat.opacity = look.opacity * 0.55;
        s.group.scale.setScalar(pulse);
        if (!reduced) {
          s.shell.rotation.y += look.spin * dt;
          s.shell.rotation.x += look.spin * 0.6 * dt;
          s.ring.rotation.z += look.spin * 0.5 * dt;
        }
        const text = status.replaceAll("_", " ");
        if (labelText[i] !== text) {
          labelText[i] = text;
          const state = labels.current[i]?.querySelector("[data-state]");
          if (state) state.textContent = text;
        }
      });

      edges.forEach((e, i) => {
        const active = edgeActive(statuses[i] ?? "idle");
        e.lineMat.opacity = active ? 0.7 : 0.22;
        e.points.visible = active && !reduced;
        if (!e.points.visible) return;
        for (let j = 0; j < PACKETS; j++) {
          const p = packetPosition(e.a, e.b, packetPhase(t, j, PACKETS));
          e.attr.setXYZ(j, p.x, p.y, p.z);
        }
        e.attr.needsUpdate = true;
      });

      renderer.render(scene, camera);

      // pin each HTML label beside its stage, projected from 3D to the screen
      stages.forEach((s, i) => {
        const label = labels.current[i];
        if (!label) return;
        s.group.getWorldPosition(tmp);
        tmp.project(camera);
        // Beside the stage, but never past the right edge: a narrow pane pulls the label back over the solid.
        const x = Math.min((tmp.x * 0.5 + 0.5) * w + 58, w - label.offsetWidth - 8);
        label.style.transform = `translate(${x.toFixed(1)}px, ${((-tmp.y * 0.5 + 0.5) * h - 14).toFixed(1)}px)`;
      });
    };

    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      // Unfocused: about 10 fps. Below full effects: about 30 fps.
      if (now - lastDraw < (isIdle() ? IDLE_FRAME_MS : budget.frameMs)) return;
      lastDraw = now;
      const dt = Math.min((now - last) / 1000, 0.1);
      last = now;
      draw(now, dt);
    };
    const redraw = () => draw(performance.now(), 0);

    const onMove = (e: PointerEvent) => {
      const r = el.getBoundingClientRect();
      px = Math.max(-1, Math.min(1, ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1));
      py = Math.max(-1, Math.min(1, ((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1));
    };
    const onLeave = () => {
      px = 0;
      py = 0;
    };
    const onVisibility = () => {
      cancelAnimationFrame(raf);
      if (!document.hidden && !reduced) {
        last = performance.now();
        raf = requestAnimationFrame(tick);
      }
    };

    resize();
    const observer = new ResizeObserver(() => {
      resize();
      if (reduced) redraw();
    });
    observer.observe(el);
    const unsubscribe = usePipelineStore.subscribe(() => {
      statuses = readStatuses();
      if (reduced) redraw();
    });
    if (reduced) {
      redraw();
    } else {
      el.addEventListener("pointermove", onMove);
      el.addEventListener("pointerleave", onLeave);
      document.addEventListener("visibilitychange", onVisibility);
      raf = requestAnimationFrame(tick);
    }

    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      unsubscribe();
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerleave", onLeave);
      document.removeEventListener("visibilitychange", onVisibility);
      world.traverse((obj) => {
        const o = obj as Mesh;
        o.geometry?.dispose();
        const m = o.material as Material | Material[] | undefined;
        if (Array.isArray(m)) m.forEach((x) => x.dispose());
        else m?.dispose();
      });
      renderer.dispose();
      renderer.forceContextLoss();
      renderer.domElement.remove();
    };
  }, [gpu, level]);

  if (unsupported) {
    return (
      <div role="status" className="h-full">
        <EmptyState icon={Box}>3D view needs WebGL, which this window does not provide. Use the 2D view.</EmptyState>
      </div>
    );
  }

  return (
    <div ref={host} role="group" aria-label="3D pipeline view" className="relative h-full w-full overflow-hidden" data-testid="pipeline-3d">
      {STAGES.map((stage, i) => (
        <div
          key={stage}
          ref={(node) => {
            labels.current[i] = node;
          }}
          data-testid={`label-${stage}`}
          className="pointer-events-none absolute top-0 left-0 whitespace-nowrap font-mono uppercase leading-tight"
          style={{ textShadow: "0 1px 6px var(--c-canvas)" }}
        >
          <span className="block text-xs font-semibold tracking-[0.16em] text-zinc-200">{stage}</span>
          <span className="sr-only"> · </span>
          <span data-state className="block text-[10px] tracking-[0.12em] text-zinc-400">
            idle
          </span>
          {models[i] ? <span className="block text-[10px] normal-case text-zinc-400">{models[i]}</span> : null}
        </div>
      ))}
    </div>
  );
}
