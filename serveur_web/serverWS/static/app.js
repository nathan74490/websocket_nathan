import * as THREE from "./three.module.min.js";

const statusPill = document.getElementById("status-pill");
const statusText = document.getElementById("status-text");
const statusMeta = document.getElementById("status-meta");
const exchangeList = document.getElementById("exchange-list");
const exchangeCount = document.getElementById("exchange-count");
const clientList = document.getElementById("client-list");
const clientCount = document.getElementById("client-count");
const canvas = document.getElementById("network-canvas");
const tooltip = document.getElementById("graph-tooltip");

const MAX_EXCHANGES = 50;

const nodes = new Map();
const links = new Map();
const pulses = [];
const manualPositions = {};

let clients = [];
let renderer;
let scene;
let camera;
let raycaster;
let serverNode = null;
let nodeGroup;
let linkGroup;
let pulseGroup;
let ringGroup;
let starField;
let hoveredNode = null;
let draggingNode = null;
let activePointerId = null;

let pointer;
let dragPlane;
let dragOffset;
let tempVec3;

const NODE_RADIUS = 1.25;
const SERVER_RADIUS = 2.1;
const COLORS = {
  server: 0xf97316,
  serverGlow: 0xfb923c,
  client: 0x2dd4bf,
  clientGlow: 0x5eead4,
  link: 0x5eead4,
  linkAlt: 0x60a5fa,
  pulse: 0xf97316,
  grid: 0x1e293b,
  gridAccent: 0x2dd4bf,
};

let pulseGeometry;
let pulseMaterial;

function safeJson(value) {
  try {
    return JSON.parse(value);
  } catch (error) {
    return {};
  }
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function setStatus(state, detail) {
  const raw = state || "connecting";
  const labels = {
    connecting: "connexion...",
    connected: "connecte",
    disconnected: "deconnecte",
    error: "erreur",
  };
  statusPill.dataset.state = raw;
  statusText.textContent = labels[raw] || "connexion...";
  if (detail) {
    statusMeta.textContent = detail;
  }
}

function formatKind(kind) {
  if (!kind) {
    return "message";
  }
  const value = String(kind).toLowerCase();
  if (value.includes("image")) {
    return "image";
  }
  if (value.includes("audio")) {
    return "audio";
  }
  if (value.includes("video")) {
    return "video";
  }
  return "texte";
}

function updateClients(list) {
  const filtered = (list || [])
    .map((name) => String(name))
    .filter((name) => name && !name.toUpperCase().startsWith("ADMIN"));
  filtered.sort((a, b) => a.localeCompare(b));
  clients = filtered;

  clientList.innerHTML = "";
  if (!clients.length) {
    const empty = document.createElement("li");
    empty.className = "client-empty";
    empty.textContent = "Aucun client connecte";
    clientList.appendChild(empty);
  } else {
    clients.forEach((name) => {
      const item = document.createElement("li");
      item.className = "client-item";
      item.innerHTML = `<span class="client-dot"></span><span class="client-name">${name}</span>`;
      clientList.appendChild(item);
    });
  }
  clientCount.textContent = String(clients.length);
  Object.keys(manualPositions).forEach((name) => {
    if (!clients.includes(name)) {
      delete manualPositions[name];
    }
  });
  refreshGraph();
}

function updateExchangeCount() {
  const count = exchangeList.querySelectorAll(".exchange-item").length;
  exchangeCount.textContent = String(count);
}

function addExchange(from, to, kind, ts) {
  if (!from) {
    return;
  }
  const time = new Date(ts ? ts * 1000 : Date.now()).toLocaleTimeString("fr-FR", {
    hour12: false,
  });
  const empty = exchangeList.querySelector(".exchange-empty");
  if (empty) {
    empty.remove();
  }

  const item = document.createElement("div");
  item.className = "exchange-item";
  const fromLabel = from === "SERVER" ? "SERVEUR" : from;
  const toLabel = to === "SERVER" ? "SERVEUR" : to;
  const path = `${fromLabel} -> ${toLabel || "?"}`;
  item.innerHTML = `
    <div class="exchange-time">${time}</div>
    <div class="exchange-path">${path}</div>
    <div class="exchange-kind">${formatKind(kind)}</div>
  `;
  exchangeList.prepend(item);

  while (exchangeList.children.length > MAX_EXCHANGES) {
    exchangeList.removeChild(exchangeList.lastChild);
  }
  updateExchangeCount();
  triggerPulse(from, to);
}

function createLabelSprite(text) {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const fontSize = 22;
  const paddingX = 14;
  const paddingY = 8;
  const font = `600 ${fontSize}px "Space Grotesk", sans-serif`;
  ctx.font = font;
  const metrics = ctx.measureText(text);
  const textWidth = Math.ceil(metrics.width);
  canvas.width = textWidth + paddingX * 2;
  canvas.height = fontSize + paddingY * 2;
  ctx.font = font;
  ctx.fillStyle = "rgba(9, 14, 28, 0.9)";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.strokeStyle = "rgba(45, 212, 191, 0.4)";
  ctx.lineWidth = 1;
  ctx.strokeRect(0.5, 0.5, canvas.width - 1, canvas.height - 1);
  ctx.fillStyle = "#e2e8f0";
  ctx.textBaseline = "middle";
  ctx.fillText(text, paddingX, canvas.height / 2);

  const texture = new THREE.CanvasTexture(canvas);
  texture.minFilter = THREE.LinearFilter;
  const material = new THREE.SpriteMaterial({ map: texture, transparent: true });
  const sprite = new THREE.Sprite(material);
  sprite.scale.set(canvas.width / 12, canvas.height / 12, 1);
  sprite.userData = { texture, material };
  return sprite;
}

function createNodeGroup(name, options) {
  const group = new THREE.Group();
  const geometry = new THREE.SphereGeometry(options.radius, 32, 32);
  const material = new THREE.MeshStandardMaterial({
    color: options.color,
    roughness: 0.35,
    metalness: 0.25,
    emissive: options.emissive,
    emissiveIntensity: 0.55,
  });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.userData = { name };
  group.add(mesh);

  const labelText = name === "SERVER" ? "SERVEUR" : name;
  const label = createLabelSprite(labelText);
  label.position.set(0, options.radius + 2.1, 0);
  group.add(label);

  group.userData = {
    name,
    mesh,
    label,
    radius: options.radius,
    target: new THREE.Vector3(),
    phase: Math.random() * Math.PI * 2,
  };
  return group;
}

function addClientNode(name) {
  const group = createNodeGroup(name, {
    radius: NODE_RADIUS,
    color: COLORS.client,
    emissive: COLORS.clientGlow,
  });
  nodeGroup.add(group);
  nodes.set(name, group);
}

function removeClientNode(name) {
  const group = nodes.get(name);
  if (!group) {
    return;
  }
  nodeGroup.remove(group);
  group.traverse((child) => {
    if (child.geometry) {
      child.geometry.dispose();
    }
    if (child.material) {
      if (child.material.map) {
        child.material.map.dispose();
      }
      child.material.dispose();
    }
  });
  nodes.delete(name);
}

function refreshGraph() {
  if (!scene) {
    return;
  }
  const current = new Set(clients);
  Array.from(nodes.keys()).forEach((name) => {
    if (!current.has(name)) {
      removeClientNode(name);
    }
  });
  clients.forEach((name) => {
    if (!nodes.has(name)) {
      addClientNode(name);
    }
  });
  layoutTargets();
  rebuildLinks();
}

function layoutTargets() {
  const count = clients.length;
  if (!count) {
    return;
  }
  const ring = clamp(10 + count * 1.3, 12, 26);
  const angleStep = (Math.PI * 2) / count;
  clients.forEach((name, index) => {
    const group = nodes.get(name);
    if (!group) {
      return;
    }
    let target = manualPositions[name];
    if (!target) {
      const angle = angleStep * index - Math.PI / 2;
      target = {
        x: Math.cos(angle) * ring,
        z: Math.sin(angle) * ring,
      };
    }
    const length = Math.hypot(target.x, target.z);
    if (length > ring * 1.4) {
      target = {
        x: (target.x / length) * ring * 1.4,
        z: (target.z / length) * ring * 1.4,
      };
    }
    group.userData.target.set(target.x, 0, target.z);
  });
}

function rebuildLinks() {
  links.forEach((line) => {
    linkGroup.remove(line);
    line.geometry.dispose();
    line.material.dispose();
  });
  links.clear();
  nodes.forEach((group, name) => {
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute(
      "position",
      new THREE.Float32BufferAttribute([0, 0, 0, 0, 0, 0], 3)
    );
    const material = new THREE.LineBasicMaterial({
      color: COLORS.link,
      transparent: true,
      opacity: 0.24,
    });
    const line = new THREE.Line(geometry, material);
    linkGroup.add(line);
    links.set(name, line);
  });
}

function getNodeGroup(name) {
  if (name === "SERVER") {
    return serverNode;
  }
  return nodes.get(name);
}

function triggerPulse(from, to) {
  if (!from || !to) {
    return;
  }
  if (to === "ALL") {
    clients.filter((name) => name !== from).forEach((target) => {
      createPulse(from, target);
    });
    return;
  }
  createPulse(from, to);
}

function createPulse(from, to) {
  const fromNode = getNodeGroup(from);
  const toNode = getNodeGroup(to);
  if (!fromNode || !toNode) {
    return;
  }
  const mesh = new THREE.Mesh(pulseGeometry, pulseMaterial.clone());
  mesh.material.transparent = true;
  mesh.material.opacity = 1;
  pulseGroup.add(mesh);
  pulses.push({
    from,
    to,
    start: performance.now(),
    duration: 1400,
    mesh,
  });
}

function initThree() {
  renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
  });
  renderer.setPixelRatio(window.devicePixelRatio || 1);

  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(42, 1, 0.1, 200);
  camera.position.set(0, 30, 40);
  camera.lookAt(0, 0, 0);

  raycaster = new THREE.Raycaster();
  pointer = new THREE.Vector2();
  dragPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  dragOffset = new THREE.Vector3();
  tempVec3 = new THREE.Vector3();
  nodeGroup = new THREE.Group();
  linkGroup = new THREE.Group();
  pulseGroup = new THREE.Group();
  ringGroup = new THREE.Group();

  const ambient = new THREE.AmbientLight(0x94a3b8, 0.55);
  scene.add(ambient);
  const keyLight = new THREE.PointLight(0x5eead4, 1.0, 120);
  keyLight.position.set(18, 32, 14);
  scene.add(keyLight);
  const rimLight = new THREE.PointLight(0x60a5fa, 0.85, 120);
  rimLight.position.set(-22, 20, -14);
  scene.add(rimLight);

  const grid = new THREE.GridHelper(70, 36, COLORS.gridAccent, COLORS.grid);
  grid.material.opacity = 0.25;
  grid.material.transparent = true;
  grid.position.y = -0.1;
  scene.add(grid);

  const ringMaterial = new THREE.MeshBasicMaterial({
    color: COLORS.linkAlt,
    transparent: true,
    opacity: 0.25,
  });
  const ring1 = new THREE.Mesh(new THREE.TorusGeometry(10.5, 0.08, 12, 90), ringMaterial);
  const ring2 = new THREE.Mesh(new THREE.TorusGeometry(14, 0.05, 12, 90), ringMaterial.clone());
  ring2.material.opacity = 0.18;
  ring2.rotation.x = Math.PI / 2;
  ringGroup.add(ring1, ring2);
  ringGroup.rotation.x = Math.PI / 2;
  scene.add(ringGroup);

  starField = createStars();
  scene.add(starField);

  serverNode = createNodeGroup("SERVER", {
    radius: SERVER_RADIUS,
    color: COLORS.server,
    emissive: COLORS.serverGlow,
  });
  nodeGroup.add(serverNode);
  scene.add(linkGroup, nodeGroup, pulseGroup);

  pulseGeometry = new THREE.SphereGeometry(0.55, 16, 16);
  pulseMaterial = new THREE.MeshStandardMaterial({
    color: COLORS.pulse,
    emissive: COLORS.pulse,
    emissiveIntensity: 0.9,
  });

  resizeRenderer();
  refreshGraph();
  animate(0);
}

function createStars() {
  const geometry = new THREE.BufferGeometry();
  const count = 140;
  const positions = new Float32Array(count * 3);
  for (let i = 0; i < count; i += 1) {
    const radius = 50 + Math.random() * 30;
    const angle = Math.random() * Math.PI * 2;
    const height = (Math.random() - 0.5) * 20;
    positions[i * 3] = Math.cos(angle) * radius;
    positions[i * 3 + 1] = height;
    positions[i * 3 + 2] = Math.sin(angle) * radius;
  }
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  const material = new THREE.PointsMaterial({
    color: 0x60a5fa,
    size: 0.35,
    transparent: true,
    opacity: 0.5,
  });
  const points = new THREE.Points(geometry, material);
  points.position.y = 4;
  return points;
}

function updateLinks(time) {
  if (!serverNode) {
    return;
  }
  let index = 0;
  links.forEach((line, name) => {
    const node = nodes.get(name);
    if (!node) {
      return;
    }
    const shimmer = (Math.sin(time * 0.001 + index) + 1) / 2;
    line.material.opacity = 0.18 + shimmer * 0.2 + (hoveredNode === name ? 0.18 : 0);
    const pos = line.geometry.attributes.position;
    pos.setXYZ(0, serverNode.position.x, serverNode.position.y + 0.2, serverNode.position.z);
    pos.setXYZ(1, node.position.x, node.position.y * 0.2, node.position.z);
    pos.needsUpdate = true;
    index += 1;
  });
}

function updatePulses(time) {
  const now = time || performance.now();
  const remaining = [];
  pulses.forEach((pulse) => {
    const progress = (now - pulse.start) / pulse.duration;
    const fromNode = getNodeGroup(pulse.from);
    const toNode = getNodeGroup(pulse.to);
    if (!fromNode || !toNode || progress >= 1) {
      pulseGroup.remove(pulse.mesh);
      if (pulse.mesh.material) {
        pulse.mesh.material.dispose();
      }
      return;
    }
    remaining.push(pulse);
    const fromPos = fromNode.position;
    const toPos = toNode.position;
    tempVec3.lerpVectors(fromPos, toPos, progress);
    tempVec3.y += Math.sin(progress * Math.PI) * 2.6 + 0.4;
    pulse.mesh.position.copy(tempVec3);
    pulse.mesh.material.opacity = 1 - progress * 0.4;
  });
  pulses.length = 0;
  pulses.push(...remaining);
}

function animate(time) {
  requestAnimationFrame(animate);
  const t = time * 0.001;

  if (serverNode) {
    const scale = 1 + Math.sin(t * 2.3) * 0.03;
    serverNode.scale.set(scale, scale, scale);
  }

  ringGroup.rotation.y = t * 0.25;
  ringGroup.rotation.z = Math.sin(t * 0.4) * 0.1;
  if (starField) {
    starField.rotation.y = t * 0.02;
  }

  let index = 0;
  nodes.forEach((group, name) => {
    const target = group.userData.target;
    group.position.lerp(target, draggingNode === name ? 0.32 : 0.08);
    group.position.y = Math.sin(t * 1.6 + group.userData.phase + index) * 0.35;
    const mesh = group.userData.mesh;
    if (mesh) {
      mesh.material.emissiveIntensity = hoveredNode === name ? 1.05 : 0.6;
    }
    index += 1;
  });

  updateLinks(time);
  updatePulses(time);
  renderer.render(scene, camera);
}

function resizeRenderer() {
  if (!renderer || !camera) {
    return;
  }
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(rect.width, 1);
  const height = Math.max(rect.height, 1);
  renderer.setSize(width, height, false);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
}

function getPointer(event) {
  const rect = canvas.getBoundingClientRect();
  const x = event.clientX - rect.left;
  const y = event.clientY - rect.top;
  pointer.x = (x / rect.width) * 2 - 1;
  pointer.y = -(y / rect.height) * 2 + 1;
  return { x, y };
}

function pickNode(event) {
  const { x, y } = getPointer(event);
  raycaster.setFromCamera(pointer, camera);
  const meshes = [];
  nodes.forEach((group) => {
    if (group.userData.mesh) {
      meshes.push(group.userData.mesh);
    }
  });
  if (serverNode && serverNode.userData.mesh) {
    meshes.push(serverNode.userData.mesh);
  }
  const hits = raycaster.intersectObjects(meshes, false);
  if (!hits.length) {
    return { name: null, x, y };
  }
  const hit = hits[0].object;
  return { name: hit.userData.name, x, y };
}

function showTooltip(name, x, y) {
  if (!tooltip) {
    return;
  }
  if (!name) {
    tooltip.style.opacity = "0";
    return;
  }
  tooltip.textContent = name === "SERVER" ? "SERVEUR" : name;
  tooltip.style.left = `${x}px`;
  tooltip.style.top = `${y}px`;
  tooltip.style.opacity = "1";
}

function handlePointerMove(event) {
  if (!scene) {
    return;
  }
  if (draggingNode) {
    const rect = canvas.getBoundingClientRect();
    getPointer(event);
    raycaster.setFromCamera(pointer, camera);
    const hit = raycaster.ray.intersectPlane(dragPlane, tempVec3);
    if (hit) {
      const x = tempVec3.x - dragOffset.x;
      const z = tempVec3.z - dragOffset.z;
      manualPositions[draggingNode] = { x, z };
      const group = nodes.get(draggingNode);
      if (group) {
        group.userData.target.set(x, 0, z);
      }
    }
    canvas.style.cursor = "grabbing";
    showTooltip(null);
    return;
  }

  const picked = pickNode(event);
  hoveredNode = picked.name;
  if (picked.name) {
    canvas.style.cursor = picked.name === "SERVER" ? "pointer" : "grab";
    showTooltip(picked.name, picked.x, picked.y);
  } else {
    canvas.style.cursor = "default";
    showTooltip(null);
  }
}

function handlePointerDown(event) {
  if (!scene) {
    return;
  }
  const picked = pickNode(event);
  if (!picked.name || picked.name === "SERVER") {
    return;
  }
  draggingNode = picked.name;
  raycaster.setFromCamera(pointer, camera);
  if (raycaster.ray.intersectPlane(dragPlane, tempVec3)) {
    dragOffset.x = tempVec3.x - nodes.get(picked.name).position.x;
    dragOffset.z = tempVec3.z - nodes.get(picked.name).position.z;
  }
  if (canvas.setPointerCapture) {
    activePointerId = event.pointerId;
    canvas.setPointerCapture(activePointerId);
  }
}

function handlePointerUp() {
  draggingNode = null;
  if (activePointerId !== null && canvas.releasePointerCapture) {
    try {
      canvas.releasePointerCapture(activePointerId);
    } catch (error) {
      // ignore
    }
  }
  activePointerId = null;
}

function handlePointerLeave() {
  hoveredNode = null;
  draggingNode = null;
  canvas.style.cursor = "default";
  showTooltip(null);
}

function startStream() {
  const source = new EventSource("/events");
  source.addEventListener("status", (event) => {
    const data = safeJson(event.data);
    const detail = data.url || data.detail || statusMeta.textContent;
    setStatus(data.state || "connecting", detail);
  });
  source.addEventListener("client_list", (event) => {
    const data = safeJson(event.data);
    updateClients(data.clients || []);
  });
  source.addEventListener("exchange", (event) => {
    const data = safeJson(event.data);
    addExchange(data.from, data.to, data.kind, data.ts);
  });
  source.onerror = () => {
    setStatus("error", "erreur de flux");
  };
}

window.addEventListener("resize", () => {
  resizeRenderer();
});

canvas.addEventListener("pointermove", handlePointerMove);
canvas.addEventListener("pointerdown", handlePointerDown);
canvas.addEventListener("pointerleave", handlePointerLeave);
window.addEventListener("pointerup", handlePointerUp);

function boot() {
  if (!THREE || !THREE.Scene) {
    setStatus("error", "three.js manquant");
    updateExchangeCount();
    startStream();
    return;
  }
  initThree();
  updateExchangeCount();
  startStream();
}

if (document.fonts && document.fonts.ready) {
  document.fonts.ready.then(boot);
} else {
  boot();
}
