"use client";

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { applyDisplayRecordTransform, buildModel, CAD_DISPLAY_MODE, loadSource } from "cadjs";
import type { CadModel } from "cadjs";
import { applyExplodedViewProgress, createExplodedViewRecordStates } from "cadjs/lib/viewer/explodedView.js";

const PLATE_SIZE = 180;
const SAFE_SIZE = 170;

function cacheBusted(url: string, version: number) {
  const value = new URL(url);
  value.searchParams.set("v", String(version));
  return value.toString();
}

function outline(size: number, color: number, z: number, dashed = false) {
  const half = size / 2;
  const geometry = new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(-half, -half, z), new THREE.Vector3(half, -half, z),
    new THREE.Vector3(half, half, z), new THREE.Vector3(-half, half, z),
    new THREE.Vector3(-half, -half, z),
  ]);
  const material = dashed
    ? new THREE.LineDashedMaterial({ color, dashSize: 3, gapSize: 2, transparent: true, opacity: 0.8 })
    : new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.9 });
  const line = new THREE.Line(geometry, material);
  if (dashed) line.computeLineDistances();
  return line;
}

export function ModelViewer({
  url,
  version,
  printValid,
  partLabels = {},
  selectedPartId,
  onSelectedPartIdChange,
}: {
  url: string | null;
  printUrl?: string | null;
  version: number;
  printValid?: boolean;
  partLabels?: Record<string, string>;
  selectedPartId?: string | null;
  onSelectedPartIdChange?: (partId: string | null) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState(CAD_DISPLAY_MODE.SOLID);
  const [exploded, setExploded] = useState(false);
  const [clip, setClip] = useState(false);
  const [internalSelected, setInternalSelected] = useState("");
  const [parts, setParts] = useState<{ id: string; name: string }[]>([]);
  const partLabelsRef = useRef(partLabels);
  const selected = selectedPartId === undefined ? internalSelected : selectedPartId ?? "";
  const selectedRef = useRef("");
  const cadModelRef = useRef<CadModel | null>(null);

  useEffect(() => {
    partLabelsRef.current = partLabels;
  }, [partLabels]);

  useEffect(() => {
    selectedRef.current = selected;
    cadModelRef.current?.update({ selection: { selectedPartIds: selected ? [selected] : [] } });
  }, [selected]);

  useEffect(() => {
    const element = host.current;
    if (!element || !url) return;
    let disposed = false;
    let frame = 0;
    let cadModel: CadModel | null = null;
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x101310);
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 5000);
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.localClippingEnabled = true;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    element.appendChild(renderer.domElement);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.07;
    scene.add(new THREE.HemisphereLight(0xe9f2df, 0x273026, 2.5));
    const key = new THREE.DirectionalLight(0xffffff, 4.2);
    key.position.set(-80, -100, 160);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0x9de46f, 2.8);
    rim.position.set(120, 80, 70);
    scene.add(rim);

    const plateGroup = new THREE.Group();
    const plate = new THREE.Mesh(
      new THREE.PlaneGeometry(PLATE_SIZE, PLATE_SIZE),
      new THREE.MeshStandardMaterial({ color: 0x252a24, roughness: 0.86, metalness: 0.02 }),
    );
    plate.position.z = -0.65;
    plateGroup.add(plate);
    const grid = new THREE.GridHelper(PLATE_SIZE, 18, 0x4f5d49, 0x343b32);
    grid.rotation.x = Math.PI / 2;
    grid.position.z = -0.5;
    plateGroup.add(grid, outline(PLATE_SIZE, 0x70786b, -0.42), outline(SAFE_SIZE, printValid === false ? 0xed7b67 : 0x9be15d, -0.36, true));
    scene.add(plateGroup);

    void (async () => {
      const source = await loadSource({
        kind: "step",
        glbUrl: cacheBusted(url, version),
        cadPath: "registered-model.step",
      });
      if (disposed) return;
      cadModel = buildModel(THREE, source, {
        displayMode: mode,
        renderPartsIndividually: true,
        selection: { selectedPartIds: selectedRef.current ? [selectedRef.current] : [] },
        clip: { enabled: clip, axis: "x", offset: 0.5 },
      });
      cadModelRef.current = cadModel;
      if (exploded) {
        const states = createExplodedViewRecordStates(THREE, cadModel.displayRecords, cadModel.bounds, {
          enabled: true, axis: "radial", spacing: 1.45, depth: 1, keepBaseGrounded: true,
        });
        applyExplodedViewProgress(THREE, states, 1);
        cadModel.displayRecords.forEach((record: unknown) => applyDisplayRecordTransform(record));
      }
      scene.add(cadModel.root as THREE.Object3D);
      setParts(cadModel.displayRecords.map((record, index: number) => ({
        id: String(record.partId || `part-${index + 1}`),
        name: String(partLabelsRef.current[String(record.partId)] || record.partName || record.partId || `Part ${index + 1}`),
      })));
      const bounds = cadModel.bounds;
      const center = new THREE.Vector3(
        (bounds.min[0] + bounds.max[0]) / 2,
        (bounds.min[1] + bounds.max[1]) / 2,
        (bounds.min[2] + bounds.max[2]) / 2,
      );
      const size = new THREE.Vector3(
        bounds.max[0] - bounds.min[0], bounds.max[1] - bounds.min[1], bounds.max[2] - bounds.min[2],
      ).length();
      controls.target.copy(center);
      camera.position.copy(center).add(new THREE.Vector3(size * 0.9, -size * 1.1, size * 0.8));
      camera.near = Math.max(size / 1000, 0.01);
      camera.far = Math.max(size * 30, 1000);
      camera.updateProjectionMatrix();
      controls.update();
    })().catch((error) => {
      if (!disposed) element.dataset.error = String(error.message || error);
    });

    const resize = () => {
      const { width, height } = element.getBoundingClientRect();
      renderer.setSize(width, height, false);
      camera.aspect = width / Math.max(height, 1);
      camera.updateProjectionMatrix();
      cadModel?.runtime?.syncScreenSpaceLineMaterials?.(width, height);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    resize();
    const animate = () => {
      controls.update();
      renderer.render(scene, camera);
      frame = requestAnimationFrame(animate);
    };
    animate();
    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      if (cadModelRef.current === cadModel) cadModelRef.current = null;
      cadModel?.dispose();
      plateGroup.traverse((object) => {
        if (object instanceof THREE.Mesh || object instanceof THREE.Line) {
          object.geometry.dispose();
          const materials = Array.isArray(object.material) ? object.material : [object.material];
          materials.forEach((material) => material.dispose());
        }
      });
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [url, version, printValid, mode, exploded, clip]);

  return <div className="cadjs-viewer">
    <div className="cadjs-controls" aria-label="CAD 显示控制">
      <button className={mode === CAD_DISPLAY_MODE.SOLID ? "active" : ""} onClick={() => setMode(CAD_DISPLAY_MODE.SOLID)}>实体+拓扑边</button>
      <button className={mode === CAD_DISPLAY_MODE.WIREFRAME ? "active" : ""} onClick={() => setMode(CAD_DISPLAY_MODE.WIREFRAME)}>线框</button>
      <button className={clip ? "active" : ""} onClick={() => setClip((value) => !value)}>剖切</button>
      <button className={exploded ? "active" : ""} onClick={() => setExploded((value) => !value)}>爆炸图</button>
    </div>
    <div className="cadjs-tree" aria-label="CAD 装配树">{parts.map((part) =>
      <button className={selected === part.id ? "active" : ""} aria-pressed={selected === part.id} key={part.id} onClick={() => {
        const next = selected === part.id ? "" : part.id;
        if (selectedPartId === undefined) setInternalSelected(next);
        onSelectedPartIdChange?.(next || null);
      }}>{part.name}</button>
    )}</div>
    <div className="model-canvas" ref={host} aria-label="cadjs 可旋转 CAD 模型预览" />
  </div>;
}
