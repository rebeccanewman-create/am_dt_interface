import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { state } from './state.js';

export class ModelViewer {
  constructor(container) {
    if (typeof container === 'string') {
      this.container = document.getElementById(container);
    } else {
      this.container = container;
    }

    if (!this.container || !this.container.appendChild) {
      throw new Error('ModelViewer needs a real HTML container element.');
    }

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x05070c);

    this.camera = new THREE.PerspectiveCamera(
      45,
      this.container.clientWidth / Math.max(this.container.clientHeight, 1),
      0.01,
      10000
    );

    this.camera.position.set(20, 18, 24);

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false
    });

    this.renderer.setPixelRatio(window.devicePixelRatio || 1);
    this.renderer.setSize(
      this.container.clientWidth,
      Math.max(this.container.clientHeight, 1)
    );

    this.container.appendChild(this.renderer.domElement);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;

    this.model = null;

    this.addLights();

    window.addEventListener('resize', () => this.resize());

    this.animate();
  }

  addLights() {
    const ambient = new THREE.AmbientLight(0xffffff, 0.85);
    this.scene.add(ambient);

    const keyLight = new THREE.DirectionalLight(0xffffff, 1.0);
    keyLight.position.set(20, 30, 20);
    this.scene.add(keyLight);

    const fillLight = new THREE.DirectionalLight(0xffffff, 0.45);
    fillLight.position.set(-20, 10, -20);
    this.scene.add(fillLight);
  }

  async loadFile(file) {
    if (!file) {
      throw new Error('No model file provided.');
    }

    console.log('Loading model file:', file.name, file.size, 'bytes');

    if (file.size === 0) {
      throw new Error(`${file.name} is 0 bytes.`);
    }

    const name = file.name.toLowerCase();

    if (name.endsWith('.stl')) {
      await this.loadSTL(file);
      return;
    }

    if (name.endsWith('.glb') || name.endsWith('.gltf')) {
      await this.loadGLTF(file);
      return;
    }

    throw new Error(`Unsupported model file type: ${file.name}`);
  }

  async loadSTL(file) {
    const buffer = await file.arrayBuffer();

    let geometry;

    try {
      const loader = new STLLoader();
      geometry = loader.parse(buffer);
    } catch (error) {
      console.error('STL parse error:', error);
      throw new Error(`Could not parse STL file: ${file.name}`);
    }

    geometry.computeVertexNormals();

    const material = new THREE.MeshStandardMaterial({
      color: 0x94a3b8,
      metalness: 0.08,
      roughness: 0.75,
      side: THREE.DoubleSide
    });

    const mesh = new THREE.Mesh(geometry, material);
    mesh.name = file.name;

    this.setModel(mesh);
  }

  async loadGLTF(file) {
    const url = URL.createObjectURL(file);

    try {
      const loader = new GLTFLoader();

      const gltf = await new Promise((resolve, reject) => {
        loader.load(url, resolve, undefined, reject);
      });

      this.setModel(gltf.scene);
    } catch (error) {
      console.error('GLTF load error:', error);
      throw new Error(`Could not load GLB/GLTF file: ${file.name}`);
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  setModel(model) {
    if (this.model) {
      this.scene.remove(this.model);
      this.disposeObject(this.model);
    }

    this.model = model;
    state.model = model;

    this.scene.add(model);
    this.centerAndFitModel(model);

    console.log('Model loaded successfully.');
  }

  centerAndFitModel(model) {
    const box = new THREE.Box3().setFromObject(model);

    if (box.isEmpty()) {
      console.warn('Model bounding box is empty.');
      return;
    }

    const size = new THREE.Vector3();
    const center = new THREE.Vector3();

    box.getSize(size);
    box.getCenter(center);

    model.position.sub(center);

    const maxDimension = Math.max(size.x, size.y, size.z);
    const distance = maxDimension * 2.6;

    this.camera.position.set(distance, distance * 0.8, distance);
    this.camera.near = Math.max(maxDimension / 1000, 0.001);
    this.camera.far = Math.max(maxDimension * 100, 1000);
    this.camera.updateProjectionMatrix();

    this.controls.target.set(0, 0, 0);
    this.controls.update();
  }

  disposeObject(object) {
    object.traverse(child => {
      if (child.geometry) {
        child.geometry.dispose();
      }

      if (child.material) {
        const materials = Array.isArray(child.material)
          ? child.material
          : [child.material];

        materials.forEach(material => {
          if (material) material.dispose();
        });
      }
    });
  }

  resize() {
    const width = this.container.clientWidth;
    const height = Math.max(this.container.clientHeight, 1);

    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();

    this.renderer.setSize(width, height);
  }

  animate() {
    requestAnimationFrame(() => this.animate());

    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }
}