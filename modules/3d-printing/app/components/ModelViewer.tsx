"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { ThreeMFLoader } from "three/examples/jsm/loaders/3MFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

const PLATE_SIZE = 180;
const SAFE_SIZE = 170;

function outline(size: number, color: number, z: number, dashed = false) {
  const half = size / 2;
  const geometry = new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(-half, -half, z),
    new THREE.Vector3(half, -half, z),
    new THREE.Vector3(half, half, z),
    new THREE.Vector3(-half, half, z),
    new THREE.Vector3(-half, -half, z),
  ]);
  const material = dashed
    ? new THREE.LineDashedMaterial({ color, dashSize: 3, gapSize: 2, transparent: true, opacity: 0.8 })
    : new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.9 });
  const line = new THREE.Line(geometry, material);
  if (dashed) line.computeLineDistances();
  return line;
}

export function ModelViewer({ url, printUrl, version, printValid }: { url: string | null; printUrl?: string | null; version: number; printValid?: boolean }) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x101310);
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 5000);
    camera.position.set(0, 0, 360);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    element.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.07;
    controls.target.set(0, 0, 0);
    controls.minDistance = 20;
    controls.maxDistance = 800;

    scene.add(new THREE.HemisphereLight(0xe9f2df, 0x273026, 2.5));
    const key = new THREE.DirectionalLight(0xffffff, 4.2);
    key.position.set(-80, -100, 160);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0x9de46f, 2.8);
    rim.position.set(120, 80, 70);
    scene.add(rim);

    const plate = new THREE.Mesh(
      new THREE.PlaneGeometry(PLATE_SIZE, PLATE_SIZE),
      new THREE.MeshStandardMaterial({ color: 0x252a24, roughness: 0.86, metalness: 0.02 }),
    );
    plate.position.z = -0.65;
    plate.receiveShadow = true;
    scene.add(plate);

    const grid = new THREE.GridHelper(PLATE_SIZE, 18, 0x4f5d49, 0x343b32);
    grid.rotation.x = Math.PI / 2;
    grid.position.z = -0.5;
    scene.add(grid);
    scene.add(outline(PLATE_SIZE, 0x70786b, -0.42));
    scene.add(outline(SAFE_SIZE, printValid === false ? 0xed7b67 : 0x9be15d, -0.36, true));

    let model: THREE.Object3D | null = null;
    const mountModel = (loaded: THREE.Object3D, fromCadGlb: boolean) => {
        model = loaded;
        // AgentCAD's GLB is Y-up; the printer bed and CAD metrics are Z-up.
        // Rotate into print coordinates before centering and dropping to Z=0.
        if (fromCadGlb) model.rotation.x = Math.PI / 2;
        model.updateMatrixWorld(true);
        const box = new THREE.Box3().setFromObject(model);
        const center = box.getCenter(new THREE.Vector3());
        model.position.sub(center);
        model.position.z += box.getSize(new THREE.Vector3()).z / 2;
        model.traverse((object) => {
          if (object instanceof THREE.Mesh) {
            object.castShadow = true;
            object.receiveShadow = true;
            object.material = new THREE.MeshStandardMaterial({ color: 0xd7ded1, roughness: 0.48, metalness: 0.05 });
          }
        });
        scene.add(model);
        const size = box.getSize(new THREE.Vector3()).length();
        // Start from the slicer's top view so the intended flat-on-bed
        // orientation is unambiguous. Dragging still enables orbit inspection.
        camera.position.set(0, 0, size * 1.65);
        camera.near = Math.max(size / 1000, 0.01);
        camera.far = size * 30;
        camera.updateProjectionMatrix();
        controls.target.set(0, 0, box.getSize(new THREE.Vector3()).z * 0.18);
        controls.update();
    };
    if (printUrl) {
      new ThreeMFLoader().load(`${printUrl}?v=${version}`, (group) => mountModel(group, false));
    } else if (url) {
      new GLTFLoader().load(`${url}?v=${version}`, (gltf) => mountModel(gltf.scene, true));
    }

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
      controls.update();
      renderer.render(scene, camera);
      frame = requestAnimationFrame(animate);
    };
    animate();

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      scene.traverse((object) => {
        if (object instanceof THREE.Mesh) {
          object.geometry.dispose();
          const materials = Array.isArray(object.material) ? object.material : [object.material];
          materials.forEach((material) => material.dispose());
        }
      });
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [url, printUrl, version, printValid]);

  return <div className="model-canvas" ref={host} aria-label="可旋转的三维模型预览" />;
}
