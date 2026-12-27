"use client";

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

export type StructureMember = {
  id: string;
  role: string;
  profile_id: string;
  profile_series: string;
  length_mm: number;
  node_span_mm?: number;
  cut_length_mm?: number;
  end_insets_mm?: number[];
  cut_start_mm?: number[];
  cut_end_mm?: number[];
  connection_mode?: string;
  asset_ref?: string | null;
};
export type StructureJoint = {
  id: string;
  connection_id: string | null;
  brace_connection_id: string | null;
  standard_bracket_quantity: number;
  brace_bracket_quantity: number;
  requires_printed_connector: boolean;
  asset_ref?: string | null;
  hardware_id?: string;
  position_mm?: number[];
  member_ids?: string[];
  orientation?: { accessible_side?: string; rail_axis?: number; support_axis?: number; normal_axis?: number };
  fastener_quantity?: number;
  t_nut_quantity?: number;
  bolt_asset_ref?: string;
  t_nut_asset_ref?: string;
  accessibility?: string;
};
export type StructureSupport = {
  id: string;
  role: string;
  asset_ref: string;
  position_mm: number[];
  rotation_deg_xyz: number[];
};
export type StructureCandidate = {
  id: string;
  members: StructureMember[];
  joints: StructureJoint[];
  supports?: StructureSupport[];
  dimensions?: {
    units: "mm";
    overall: { id: string; value_mm: number; start_mm: number[]; end_mm: number[]; extension_lines: number[][][] }[];
    joint_extensions: { id: string; joint_id: string; asset_ref?: string; start_mm: number[]; end_mm: number[] }[];
  };
};
export type StructureCategory = "profiles" | "panels" | "external" | "drives" | "electronics" | "brackets" | "braces" | "printed" | "supports" | "loads" | "keepouts" | "dimensions";
export type StructureSelection = {
  kind: "member" | "joint" | "support" | "load" | "keepout";
  id: string;
  member?: StructureMember;
  joint?: StructureJoint;
  support?: StructureSupport;
};

function structureName(name: string): [string, string] | null {
  const match = name.match(/^(member|joint|support|load|keepout)[:_]?(.+)$/);
  if (!match) return null;
  return [match[1], match[1] === "joint" ? match[2].split(":")[0] : match[2]];
}

function categoryFor(name: string, candidate: StructureCandidate): StructureCategory | null {
  if (name.startsWith("dimension:")) return "dimensions";
  const parsed = structureName(name);
  if (!parsed) return null;
  const [prefix, id] = parsed;
  if (prefix === "member") {
    const member = candidate.members.find((item) => item.id === id);
    if (member?.role === "printed-part") return "printed";
    if (member?.role === "electronics") return "electronics";
    if (member?.role === "drive") return "drives";
    if (["back-panel", "shelf-panel", "side-panel", "door-panel"].includes(member?.role ?? "")) return "panels";
    if (member?.role === "external-component") return "external";
    return member?.role === "brace" ? "braces" : "profiles";
  }
  if (prefix === "joint") {
    const joint = candidate.joints.find((item) => item.id === id);
    return joint?.requires_printed_connector ? "printed" : "brackets";
  }
  if (prefix === "support") return "supports";
  if (prefix === "load") return "loads";
  if (prefix === "keepout") return "keepouts";
  return null;
}

function dimensionLabel(text: string, position: THREE.Vector3, size: number) {
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 128;
  const context = canvas.getContext("2d")!;
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = "rgba(16,19,16,.88)";
  context.fillRect(8, 16, 496, 96);
  context.strokeStyle = "#b5ff63";
  context.lineWidth = 4;
  context.strokeRect(8, 16, 496, 96);
  context.fillStyle = "#f4f7ed";
  context.font = "600 46px ui-monospace, SFMono-Regular, Menlo, monospace";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText(text, 256, 64);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture, transparent: true, depthTest: false }));
  sprite.position.copy(position);
  sprite.scale.set(size * 4, size, 1);
  sprite.renderOrder = 20;
  return sprite;
}

function dimensionGroup(candidate: StructureCandidate) {
  const group = new THREE.Group();
  group.name = "dimension:all";
  group.userData.category = "dimensions" satisfies StructureCategory;
  const overallMaterial = new THREE.LineBasicMaterial({ color: 0xb5ff63, depthTest: false, transparent: true, opacity: .95 });
  const witnessMaterial = new THREE.LineBasicMaterial({ color: 0x81966d, depthTest: false, transparent: true, opacity: .78 });
  const axisMaterial = new THREE.LineDashedMaterial({ color: 0xffb44a, dashSize: 10, gapSize: 7, depthTest: false, transparent: true, opacity: .9 });
  const addLine = (name: string, points: number[][], material: THREE.LineBasicMaterial | THREE.LineDashedMaterial) => {
    const geometry = new THREE.BufferGeometry().setFromPoints(points.map((point) => new THREE.Vector3(point[0], point[1], point[2])));
    const line = new THREE.Line(geometry, material);
    line.name = `dimension:${name}`;
    line.userData.category = "dimensions" satisfies StructureCategory;
    line.renderOrder = 10;
    if (line instanceof THREE.Line && material instanceof THREE.LineDashedMaterial) line.computeLineDistances();
    group.add(line);
  };
  for (const dimension of candidate.dimensions?.overall ?? []) {
    addLine(dimension.id, [dimension.start_mm, dimension.end_mm], overallMaterial);
    dimension.extension_lines.forEach((line, index) => addLine(`${dimension.id}:witness-${index + 1}`, line, witnessMaterial));
    const start = new THREE.Vector3(...dimension.start_mm as [number, number, number]);
    const end = new THREE.Vector3(...dimension.end_mm as [number, number, number]);
    const labelSize = Math.max(dimension.value_mm * .035, 38);
    const labelPosition = start.clone().add(end).multiplyScalar(.5);
    if (dimension.id !== "overall-height") labelPosition.y -= labelSize * 1.15;
    const label = dimensionLabel(`${dimension.value_mm.toFixed(0)} mm`, labelPosition, labelSize);
    label.name = `dimension:${dimension.id}:label`;
    label.userData.category = "dimensions" satisfies StructureCategory;
    group.add(label);
  }
  for (const extension of candidate.dimensions?.joint_extensions ?? []) addLine(extension.id, [extension.start_mm, extension.end_mm], axisMaterial);
  return group;
}

function selectionFor(name: string, candidate: StructureCandidate): StructureSelection | null {
  const parsed = structureName(name);
  if (!parsed) return null;
  const [prefix, id] = parsed;
  if (prefix === "member") return { kind: "member", id, member: candidate.members.find((item) => item.id === id) };
  if (prefix === "joint") return { kind: "joint", id, joint: candidate.joints.find((item) => item.id === id) };
  if (prefix === "support") return { kind: "support", id, support: candidate.supports?.find((item) => item.id === id) };
  if (["load", "keepout"].includes(prefix)) return { kind: prefix as StructureSelection["kind"], id };
  return null;
}

export function StructureViewer({
  url,
  candidate,
  visible,
  onSelect,
  mode = "technical",
  highlightedIds = [],
}: {
  url: string | null;
  candidate: StructureCandidate | null;
  visible: Record<StructureCategory, boolean>;
  onSelect: (selection: StructureSelection | null) => void;
  mode?: "technical" | "perspective";
  highlightedIds?: string[];
}) {
  const host = useRef<HTMLDivElement>(null);
  const candidateRef = useRef(candidate);
  const visibleRef = useRef(visible);
  const onSelectRef = useRef(onSelect);
  const highlightedRef = useRef(highlightedIds);
  const [error, setError] = useState<string | null>(null);
  const candidateId = candidate?.id;

  useEffect(() => { candidateRef.current = candidate; }, [candidate]);
  useEffect(() => { visibleRef.current = visible; }, [visible]);
  useEffect(() => { onSelectRef.current = onSelect; }, [onSelect]);
  useEffect(() => { highlightedRef.current = highlightedIds; }, [highlightedIds]);

  useEffect(() => {
    const element = host.current;
    const initialCandidate = candidateRef.current;
    if (!element || !url || !initialCandidate) return;
    setError(null);
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(mode === "perspective" ? 0xd8d3c8 : 0x101310);
    const camera = new THREE.PerspectiveCamera(38, 1, 1, 10000);
    camera.position.set(900, 700, 1000);
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.12;
    renderer.shadowMap.enabled = mode === "perspective";
    element.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    // Keep engineering inspection views deterministic: a released drag must
    // stop immediately instead of continuing to spin the assembly.
    controls.enableDamping = false;
    controls.minDistance = 30;
    controls.maxDistance = 10000;
    scene.add(new THREE.HemisphereLight(0xf3f6f8, 0x25282b, 2.6));
    const key = new THREE.DirectionalLight(0xffffff, 3.8);
    key.position.set(-600, 900, 500);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0xdce8f2, 1.35);
    rim.position.set(700, 300, -500);
    scene.add(rim);
    if (mode === "perspective") {
      const ground = new THREE.Mesh(new THREE.PlaneGeometry(6000, 6000), new THREE.ShadowMaterial({ color: 0x302d28, opacity: .22 }));
      ground.rotation.x = -Math.PI / 2;
      ground.position.y = -2;
      ground.receiveShadow = true;
      scene.add(ground);
      const grid = new THREE.GridHelper(5000, 50, 0x8d887d, 0xbab4a8);
      grid.position.y = -1;
      scene.add(grid);
    }

    let model: THREE.Object3D | null = null;
    const selectable: THREE.Object3D[] = [];
    new GLTFLoader().load(url, (gltf) => {
      model = gltf.scene;
      const dimensions = dimensionGroup(candidateRef.current ?? initialCandidate);
      dimensions.visible = visibleRef.current.dimensions;
      model.add(dimensions);
      model.traverse((object) => {
        const category = categoryFor(object.name, candidateRef.current ?? initialCandidate);
        if (category) {
          object.traverse((descendant) => {
            descendant.userData.structureName = object.name;
            descendant.userData.category = category;
            descendant.visible = visibleRef.current[category];
          });
        }
        if (object instanceof THREE.Mesh) {
          object.material = Array.isArray(object.material) ? object.material.map((material) => material.clone()) : object.material.clone();
          selectable.push(object);
          object.castShadow = true;
          object.receiveShadow = true;
        }
      });
      scene.add(model);
      const box = new THREE.Box3().setFromObject(model);
      const center = box.getCenter(new THREE.Vector3());
      const size = Math.max(box.getSize(new THREE.Vector3()).length(), 100);
      controls.target.copy(center);
      camera.position.copy(center).add(mode === "perspective" ? new THREE.Vector3(size * 1.05, size * .55, size * 1.2) : new THREE.Vector3(size * .85, size * .62, size * .9));
      camera.near = Math.max(size / 1000, .1);
      camera.far = size * 20;
      camera.updateProjectionMatrix();
      controls.update();
    }, undefined, () => setError("结构预览缺失、已损坏或哈希不匹配"));

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const click = (event: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.set(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
      raycaster.setFromCamera(pointer, camera);
      const hit = raycaster.intersectObjects(selectable, true).find((item) => item.object.visible);
      let object: THREE.Object3D | null = hit?.object ?? null;
      while (object && !object.userData.structureName) object = object.parent;
      const currentCandidate = candidateRef.current;
      onSelectRef.current(object && currentCandidate ? selectionFor(object.userData.structureName, currentCandidate) : null);
    };
    renderer.domElement.addEventListener("pointerup", click);

    const resize = () => {
      const { width, height } = element.getBoundingClientRect();
      renderer.setSize(width, height, false);
      camera.aspect = width / Math.max(height, 1);
      camera.updateProjectionMatrix();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    resize();
    let frame = 0;
    const animate = () => {
      if (model) model.traverse((object) => {
        const category = object.userData.category as StructureCategory | undefined;
        if (category) object.visible = visibleRef.current[category];
        if (object instanceof THREE.Mesh) {
          const structure = String(object.userData.structureName || "");
          const parsed = structureName(structure);
          const highlighted = highlightedRef.current.length > 0 && Boolean(parsed && highlightedRef.current.includes(parsed[1]));
          const materials = Array.isArray(object.material) ? object.material : [object.material];
          for (const material of materials) {
            if (material instanceof THREE.MeshStandardMaterial) {
              material.emissive.setHex(highlighted ? 0xb5ff63 : 0x000000);
              material.emissiveIntensity = highlighted ? .8 : 0;
            }
          }
        }
      });
      controls.update();
      renderer.render(scene, camera);
      frame = requestAnimationFrame(animate);
    };
    animate();

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      renderer.domElement.removeEventListener("pointerup", click);
      controls.dispose();
      scene.traverse((object) => {
        if (object instanceof THREE.Mesh) {
          object.geometry.dispose();
          const materials = Array.isArray(object.material) ? object.material : [object.material];
          materials.forEach((material) => material.dispose());
        } else if (object instanceof THREE.Line) {
          object.geometry.dispose();
          const materials = Array.isArray(object.material) ? object.material : [object.material];
          materials.forEach((material) => material.dispose());
        } else if (object instanceof THREE.Sprite) {
          object.material.map?.dispose();
          object.material.dispose();
        }
      });
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [url, candidateId, mode]);

  return <div className="model-canvas structure-canvas" ref={host} aria-label="可旋转、缩放和点选的结构方案">
    {error && <div className="structure-load-error">{error}</div>}
  </div>;
}
