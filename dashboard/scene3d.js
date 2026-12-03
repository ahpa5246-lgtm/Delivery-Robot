/* Interactive 3D visualization of a deterministic 2D replay.
   Three.js r147 © Three.js authors (MIT), vendored locally.
   Robot profiles are ORIGINAL geometric approximations inspired by named open-source
   architectures, never upstream meshes or certified kinematics.
   The 3D scene does not send commands to ROS/Gazebo. */
'use strict';
(() => {
  const T = window.THREE;
  const competition = new URLSearchParams(location.search).get('view') === 'competition';
  const stageReadout = document.getElementById('competition-readout');
  const physicsButton=document.getElementById('physics-recording');
  const physicsTimeline=document.getElementById('physics-timeline');
  const physicsStatus=document.getElementById('physics-recording-status');
  let recording=null, recordingStart=0, recordingTime=0, recordingRequest=0;
  const root = document.getElementById('scene3d');
  const status = document.getElementById('scene-status');
  const modelSelect = document.getElementById('robot-profile');
  const worldSelect = document.getElementById('world-preset');
  const sourceLink = document.getElementById('profile-source');
  const stage = document.getElementById('stage-viewport');
  const view3d = document.getElementById('view3d');
  const view2d = document.getElementById('view2d');
  const canvas2d = document.getElementById('map');
  const nav = {
    cdr: ['CDR-01 delivery concept', 'https://github.com/ahpa5246-lgtm/Delivery-Robot'],
    six: ['6-wheel delivery concept', 'https://github.com/Pouya-Mansournia/Delivery-Robot-ROS'],
    mecanum: ['Mecanum indoor concept', 'https://github.com/mohmedatwa/delivery_robot'],
    rbot: ['Jazzy AMR concept', 'https://github.com/rlxai/rbot'],
    lino: ['4WD modular concept', 'https://github.com/linorobot/linorobot2'],
    clearpath: ['Outdoor rover concept', 'https://github.com/clearpathrobotics/clearpath_simulator'],
    tb4: ['Compact TurtleBot4 concept', 'https://github.com/turtlebot/turtlebot4_simulator'],
    palash: ['Warehouse AMR concept', 'https://github.com/PalashMendhe/robotics-amr-ws'],
    tb3: ['TurtleBot3 concept', 'https://github.com/ROBOTIS-GIT/turtlebot3_simulations']
  };
  function updateProfileLink() {
    const choice = nav[modelSelect.value] || nav.cdr;
    sourceLink.href = choice[1];
    sourceLink.textContent = choice[0] + ' ↗';
  }
  if (!root || !T) {
    if (status) status.textContent = '3D renderer unavailable; 2D map is still usable.';
    if (root) root.hidden = true;
    return;
  }
  let renderer;
  try {
    renderer = new T.WebGLRenderer({antialias:true, alpha:false, powerPreference:'high-performance'});
  } catch (err) {
    status.textContent = 'WebGL is unavailable: ' + err.message + ' — switch to 2D.';
    root.hidden = true;
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.25));
  renderer.setSize(Math.max(300, root.clientWidth), Math.max(240, root.clientHeight), false);
  renderer.setClearColor(0x132c3c);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  renderer.outputEncoding = T.sRGBEncoding;
  renderer.toneMapping = T.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.70;
  root.appendChild(renderer.domElement);
  renderer.domElement.setAttribute('aria-label', 'Interactive three-dimensional campus and robot replay');
  const scene = new T.Scene();
  const previewScene = new T.Scene();
  previewScene.background = new T.Color(0x17323b);
  previewScene.add(new T.HemisphereLight(0xd9f4ff,0x28404b,1.7));
  const previewLight = new T.DirectionalLight(0xffe5bf,2.2);
  previewLight.position.set(3,6,4);previewScene.add(previewLight);
  const previewCamera = new T.PerspectiveCamera(44,1,0.1,30);
  previewCamera.position.set(1.95,1.85,2.4);
  previewCamera.lookAt(0,.45,0);
  let previewRobot=null;
  scene.background = new T.Color(0x142b3b);
  scene.fog = new T.Fog(0x142b3b, 26, 85);
  const camera = new T.PerspectiveCamera(48, 1, 0.1, 170);
  const target = new T.Vector3(16,0,-10);
  let orbitAz = Math.PI*0.28, orbitElevation=0.69, orbitRadius=root.clientWidth<650?40:29;
  let cameraMode = competition ? 'cinematic' : 'orbit', dragging=false, oldX=0, oldY=0;
  function setPose() {
    const horizontal = orbitRadius*Math.cos(orbitElevation);
    camera.position.set(target.x+Math.cos(orbitAz)*horizontal,
      target.y+orbitRadius*Math.sin(orbitElevation),
      target.z+Math.sin(orbitAz)*horizontal);
    camera.lookAt(target);
  }
  camera.position.set(39,30,19);setPose();
  const hemi = new T.HemisphereLight(0xcdeafa,0x243b45,0.90);scene.add(hemi);
  const sun = new T.DirectionalLight(0xffe6bb,1.55);
  sun.position.set(12,33,8);sun.castShadow=true;
  sun.shadow.mapSize.set(1024,1024);
  sun.shadow.camera.left=-30;sun.shadow.camera.right=30;
  sun.shadow.camera.top=30;sun.shadow.camera.bottom=-30;
  sun.shadow.bias=-0.0007;scene.add(sun);
  const mat = (c, extra={})=>new T.MeshStandardMaterial({color:c, roughness:0.78, metalness:0.08, ...extra});
  const grass=mat(0x315646), road=mat(0x3e515b), pavers=mat(0x7c8981),
        pavement=mat(0x828c90), dark=mat(0x27323e), rubber=mat(0x141c23),
        cyan=mat(0x68f0c7,{emissive:0x0b5b4a,emissiveIntensity:0.5}),
        amber=mat(0xfacb83,{emissive:0x775621,emissiveIntensity:0.2}),
        glass=mat(0x87c0ce,{roughness:0.2,metalness:0.22,transparent:true,opacity:0.72});
  const environment = new T.Group();scene.add(environment);
  const pathGroup=new T.Group();scene.add(pathGroup);
  let robot=null, map=null, lastRun=null, playbackTime=0, cameraSnap=true;
  let lastAnim=performance.now(), lastX=2,lastY=2;
  const cube=(parent,w,h,d,color,x,y,z,shadow=true)=>{
    const mesh=new T.Mesh(new T.BoxGeometry(w,h,d),color);
    mesh.position.set(x,y,z);mesh.castShadow=shadow&&(w*h*d>.10);mesh.receiveShadow=true;parent.add(mesh);return mesh;
  };
  const cyl=(parent,r1,r2,height,color,x,y,z,axis=null)=>{
    const m=new T.Mesh(new T.CylinderGeometry(r1,r2,height,12),color);
    m.position.set(x,y,z);if(axis)m.rotation.set(...axis);
    m.castShadow=true;m.receiveShadow=true;parent.add(m);return m;
  };
  const sphere=(parent,r,color,x,y,z)=>{
    const m=new T.Mesh(new T.SphereGeometry(r,10,8),color);
    m.position.set(x,y,z);m.castShadow=true;parent.add(m);return m;
  };
  const line=(parent,points,color,linewidth=1)=>{
    if(points.length<2)return null;
    const geom=new T.BufferGeometry().setFromPoints(points.map(p=>new T.Vector3(p[0],p[1],p[2])));
    const o=new T.Line(geom,new T.LineBasicMaterial({color,linewidth}));
    parent.add(o);return o;
  };
  function signText(parent,label,x,y,z,w=2){
    const c=document.createElement('canvas');c.width=512;c.height=128;
    const g=c.getContext('2d');g.clearRect(0,0,512,128);
    g.fillStyle='rgba(12,31,42,.88)';g.fillRect(0,0,512,128);
    g.strokeStyle='#7ecbbb';g.lineWidth=6;g.strokeRect(5,5,502,118);
    g.textAlign='center';g.textBaseline='middle';g.fillStyle='#e9f5ed';
    g.font='bold 49px system-ui';g.fillText(label,256,64,494);
    const texture=new T.CanvasTexture(c);texture.encoding=T.sRGBEncoding;
    const plane=new T.Mesh(new T.PlaneGeometry(w,w/4),new T.MeshBasicMaterial({map:texture,transparent:true,side:T.DoubleSide}));
    plane.position.set(x,y,z);plane.rotation.x=-Math.PI/2;parent.add(plane);return plane;
    return plane;
  }
  function treeAt(x,z,i){
    const r=0.65+(i%3)*0.10;
    cyl(environment,0.10,0.14,1.25,mat(0x5b4833),x,0.62,z);
    sphere(environment,r,mat((i%2)?0x4d8556:0x377665),x,1.65,z);
    sphere(environment,r*.65,mat(0x66a475),x+0.28,2.00,z-0.12);
  }
  function lampAt(x,z){
    cyl(environment,.055,.065,3.4,mat(0x667783),x,1.7,z);
    cube(environment,.52,.14,.30,dark,x,3.39,z,false);
    cube(environment,.40,.05,.23,mat(0xffe6b4,{emissive:0xffca76,emissiveIntensity:.7}),x,3.30,z,false);
  }
  function benchAt(x,z,rotate=false){
    const g=new T.Group();g.position.set(x,0,z);if(rotate)g.rotation.y=Math.PI/2;
    cube(g,1.2,.14,.4,mat(0x937054),0,.48,0);
    cube(g,1.2,.47,.10,mat(0x906c55),0,.79,-.23);
    for(const s of [-.43,.43])cube(g,.07,.38,.37,dark,s,.22,0);
    environment.add(g);
  }
  function building(i,[x0,y0,x1,y1],theme){
    // The original physical obstacle footprint is intentionally unchanged.
    // Layered, dimensioned façade architecture supplies actual 3D depth and
    // readable scale instead of a flat schematic cuboid.
    const w=x1-x0,d=y1-y0,cx=(x0+x1)/2,cz=-(y0+y1)/2;
    const height=(i===3?1.6:3.0+i*.4);
    const stone=mat([0xc5d0c7,0xd9c6a7,0xa9bfc7,0xafc5a9][i]);
    const structural=mat(0x6f8890,{roughness:.76});
    const trim=mat(0x304f62,{metalness:.40,roughness:.48});
    const glazing=mat(0x548d9b,{roughness:.16,metalness:.22,transparent:true,opacity:.83});
    const sill=mat(0xe3d7bd);
    const roof=mat(0x455c64);
    const front=-y0,back=-y1;
    cube(environment,w,height,d,stone,cx,height/2,cz);
    cube(environment,w+.40,.21,d+.40,roof,cx,height+.09,cz);
    // Brick plinth, projecting corners and restrained horizontal façade bands.
    for(const z of [front,back]){
      cube(environment,w+.16,.18,.12,structural,cx,.17,z);
      cube(environment,w+.18,.12,.10,structural,cx,height*.53,z);
      cube(environment,w+.17,.14,.12,trim,cx,height-.13,z);
      for(const edge of [x0+.08,x1-.08])
        cube(environment,.21,height,.24,structural,edge,height/2,z);
    }
    for(const x of [x0,x1]){
      cube(environment,.12,.20,d+.12,structural,x,.15,cz);
      cube(environment,.13,.13,d+.17,trim,x,height-.15,cz);
    }
    // Deep windows, actual frames, sills and mullions on both long elevations.
    const floorCount=i===3?1:2;
    const bays=Math.max(2,Math.min(4,Math.floor(w/1.35)));
    for(let floor=0;floor<floorCount;floor++){
      const yy=height*.35+floor*(height*.34);
      for(let bay=0;bay<bays;bay++){
        const xx=x0+(bay+.5)*w/bays;
        if(bay===Math.floor(bays/2)&&floor===0)continue; // entrance bay
        for(const z of [front+.082,back-.082]){
          cube(environment,.81,.77,.045,trim,xx,yy,z);
          cube(environment,.68,.63,.055,glazing,xx,yy,z+(z===front?-.03:.03));
          cube(environment,.045,.67,.09,sill,xx,yy,z);
          cube(environment,.87,.08,.16,sill,xx,yy-.41,z);
          cube(environment,.85,.11,.14,trim,xx,yy+.41,z);
        }
      }
    }
    // Recessed lobby, accessible visual threshold and a substantial canopy.
    cube(environment,1.43,1.72,.17,trim,cx,.88,front+.07);
    cube(environment,1.17,1.54,.11,glazing,cx,.79,front-.05);
    cube(environment,.055,1.55,.13,sill,cx,.79,front-.13);
    cube(environment,1.8,.16,.70,structural,cx,1.82,front-.35);
    for(const x of [cx-.74,cx+.74])cube(environment,.10,1.8,.26,structural,x,.9,front-.19);
    cube(environment,1.65,.09,.45,sill,cx,.045,front-.23);
    // Parapet, solar glass and rooftop utility enclosures increase silhouette detail.
    for(const z of [front+.22,back-.22])
      cube(environment,w+.10,.26,.10,trim,cx,height+.28,z);
    for(const x of [x0+.20,x1-.20])
      cube(environment,.10,.26,d+.03,trim,x,height+.28,cz);
    const skylight=mat(0x31788b,{metalness:.38,roughness:.23});
    for(let k=0;k<2;k++){
      const xx=x0+w*(.30+.40*k);
      cube(environment,Math.min(1.25,w*.27),.07,Math.min(1.25,d*.24),trim,xx,height+.24,cz);
      cube(environment,Math.min(1.08,w*.23),.08,Math.min(1.08,d*.20),skylight,xx,height+.30,cz);
    }
    const facility=theme==='warehouse'?['LOADING A','STORAGE B','SORTING','GARDEN'][i]:
      ['WEST WING','NORTH WING','EAST WING','GREENHOUSE'][i];
    signText(environment,facility,cx,height+.50,cz,Math.min(w*1.0,2.8));
  }
  function addStop(name,p){
    cyl(environment,.32,.32,.035,mat(name==='depot'?0xeebd7d:0x62d9bb,{emissive:0x093e36}),p[0],.045,-p[1]);
    cyl(environment,.21,.21,.045,mat(0x193946),p[0],.065,-p[1]);
    const words={depot:'DOCK',engineering:'ENGINEERING',library:'LIBRARY',student_center:'STUDENT CENTER'};
    signText(environment,words[name]||name,p[0],.11,-p[1]-.7,2.0);
  }
  const steel = mat(0x414750,{metalness:.48,roughness:.43});
  const panelSteel = mat(0x606871,{metalness:.28,roughness:.52});
  const yellow = mat(0xf9bf38,{roughness:.45});
  const tubeLight = mat(0xe7f4ff,{emissive:0xd0e6ff,emissiveIntensity:1.6});
  const concreteCanvas = document.createElement('canvas');
  concreteCanvas.width = concreteCanvas.height = 256;
  const concreteContext = concreteCanvas.getContext('2d');
  const pixels = concreteContext.createImageData(256,256);
  let noise = 42;
  for(let y=0; y<256; y++) for(let x=0; x<256; x++){
    noise = (Math.imul(noise,1664525)+1013904223)>>>0;
    const grain = 113 + (noise>>>28) + Math.round(4*Math.sin(x*.08)*Math.sin(y*.07));
    const mark = (Math.abs(x-128)<2&&Math.abs(y-128)<6)||
      (Math.abs(y-128)<2&&Math.abs(x-128)<6);
    const tone = mark ? 187 : x===0||y===0 ? grain-15 : grain;
    pixels.data.set([tone,tone,tone+3,255],(y*256+x)*4);
  }
  concreteContext.putImageData(pixels,0,0);
  const concrete = new T.CanvasTexture(concreteCanvas);
  concrete.wrapS = concrete.wrapT = T.RepeatWrapping;
  concrete.repeat.set(11,7);concrete.encoding=T.sRGBEncoding;
  const concreteMat = mat(0xcdd1d4,{map:concrete,roughness:.76,metalness:.07});

  function warehouseHall(data) {
    const w=data.width_m||32, h=data.height_m||20;
    // Walls sit outside the map; the open trusses clear the robot and racking.
    for(const x of [-.18,w+.18]) {
      for(let y=1;y<h;y+=2)cube(environment,.16,5.2,2,panelSteel,x,2.60,-y,false);
      for(let y=0;y<=h;y+=4)cube(environment,.30,5.2,.22,steel,x,2.60,-y);
    }
    for(const z of [.18,-h-.18]) {
      for(let x=1;x<w;x+=2)cube(environment,2,5.2,.16,panelSteel,x,2.60,z,false);
      for(let x=0;x<=w;x+=4)cube(environment,.22,5.2,.30,steel,x,2.60,z);
    }
    for(let x=2;x<w;x+=4) {
      cube(environment,.14,.28,h,steel,x,4.95,-h/2,false);
      for(let y=2;y<h;y+=4)cube(environment,.22,.085,2.4,tubeLight,x,4.68,-y,false);
    }
    for(const [name,[x,y]] of Object.entries(data.stops)){
      for(const offset of [-.64,.64]){
        cube(environment,1.28,.004,.038,yellow,x,.020,-y+offset,false);
        cube(environment,.038,.004,1.28,yellow,x+offset,.020,-y,false);
      }
      signText(environment,({depot:'CHARGE',engineering:'LOADING',library:'HANDOVER',
        student_center:'SORTING'})[name],x,.025,-y+.94,1.28);
    }
  }

  const rackSteel=mat(0x292e37,{metalness:.45,roughness:.43});
  const cardboard=[mat(0xb48654),mat(0x94714c),mat(0xd1ab79)];
  const freight=mat(0x6d777c,{metalness:.18,roughness:.62});
  const parcelTape=mat(0xe4cdab);
  const rackUnit=new T.BoxGeometry(1,1,1);
  function rackFace(parent,length,depth) {
    const parts=new Map();
    function part(width,height,length,material,x,y,z){
      if(!parts.has(material))parts.set(material,[]);
      parts.get(material).push([width,height,length,x,y,z]);
    }
    const bays=Math.max(1,Math.floor(length/.94)), pitch=length/bays;
    for(let i=0;i<=bays;i++){
      const x=i*pitch-length/2;
      part(.055,2.70,.066,panelSteel,x,1.35,0);
      part(.065,.17,.086,yellow,x,.09,-.008,false);
    }
    const shelves=[.23,.84,1.49,2.16];
    for(const [level,y] of shelves.entries()){
      part(length,.085,depth,rackSteel,0,y,depth/2,false);
      part(length,.035,.035,panelSteel,0,y+.023,.012,false);
      for(let i=0;i<bays;i++){
        if((i+level*3)%7===1)continue;
        const x=(i+.5)*pitch-length/2;
        const height=.21+((i+2*level)%4)*.056;
        const width=pitch*(.52+((i+level)%3)*.10);
        const z=depth*.51;
        const carton=(i+level)%4===2?freight:cardboard[(i+level)%3];
        part(width,height,depth*.72,carton,x,y+.044+height/2,z);
        if(carton!==freight){
          part(.045,.005,depth*.72,parcelTape,x,y+.046+height,z,false);
          part(.118,.042,.007,parcelTape,x-width*.23,y+.13,z-depth*.36,false);
        }
      }
    }
    const transform=new T.Matrix4();
    for(const [material,items] of parts){
      const mesh=new T.InstancedMesh(rackUnit,material,items.length);
      items.forEach(([w,h,d,x,y,z],index)=>{
        transform.makeScale(w,h,d);transform.setPosition(x,y,z);
        mesh.setMatrixAt(index,transform);
      });
      mesh.castShadow=mesh.receiveShadow=true;parent.add(mesh);
    }
  }
  function warehouseBlock([x0,y0,x1,y1],i) {
    const w=x1-x0,d=y1-y0,x=(x0+x1)/2,z=-(y0+y1)/2;
    if(i===3){
      cube(environment,w,.8,d,steel,x,.4,z);
      cube(environment,w*.97,.045,d*.97,yellow,x,.77,z,false);
      return;
    }
    const depth=.41;
    // Keep the rack faces inside the registered collision envelope.
    cube(environment,w-depth*2,2.76,d-depth*2,steel,x,1.38,z);
    for(const [fx,fz,angle,length] of [
      [x,-y1,0,w-.14],[x,-y0,Math.PI,w-.14],
      [x0,z,Math.PI/2,d-.14],[x1,z,-Math.PI/2,d-.14]
    ]){
      const face=new T.Group();
      face.position.set(fx,0,fz);face.rotation.y=angle;environment.add(face);
      rackFace(face,length,depth);
    }
    signText(environment,['LOADING A','STAGING B','SORTING C'][i],x,2.80,z,2.4);
  }

  function constructEnvironment(data){
    map=data;
    environment.clear();
    const warehouse=worldSelect.value==='warehouse';
    cameraSnap=true;
    if(worldSelect.value==='warehouse'){
      scene.background.setHex(0x13171e);scene.fog.color.setHex(0x13171e);
      hemi.intensity=.70;sun.intensity=1.06;
    }else{
      scene.background.setHex(0x142b3b);scene.fog.color.setHex(0x142b3b);
      hemi.intensity=1.0;sun.intensity=1.50;
    }
    const base=cube(environment,warehouse?32:35,.36,warehouse?20:23,
      warehouse?concreteMat:grass,16,-.18,-10);
    base.castShadow=false;
    if(warehouse)warehouseHall(data);
    else{
      for(const y of [7,14])cube(environment,32,.035,1.75,pavers,16,.018,-y,false);
      for(const x of [6.5,16,26])cube(environment,1.65,.037,20,pavers,x,.022,-10,false);
      cube(environment,5,.035,3.1,road,3.5,.02,-2.5,false);
    }
    data.buildings.forEach((bounds,i)=>{
      const start=environment.children.length;
      if(warehouse)warehouseBlock(bounds,i);
      else building(i,bounds,worldSelect.value);
      for(const item of environment.children.slice(start))item.userData.buildingIndex=i;
    });
    if(!warehouse)Object.entries(data.stops).forEach(([name,p])=>addStop(name,p));
    status.textContent='INTERACTIVE 3D — KINEMATIC REPLAY / NOT GAZEBO';
    window.dispatchEvent(new CustomEvent('cdr:environment',{detail:{environment,theme:worldSelect.value,map:data}}));
  }
  function shellPart(parent,length,width,height,radius,material,x,y,z) {
    const halfLength=length/2, halfWidth=width/2;
    const shape=new T.Shape();
    shape.moveTo(-halfLength+radius,-halfWidth);
    shape.lineTo(halfLength-radius,-halfWidth);
    shape.quadraticCurveTo(halfLength,-halfWidth,halfLength,-halfWidth+radius);
    shape.lineTo(halfLength,halfWidth-radius);
    shape.quadraticCurveTo(halfLength,halfWidth,halfLength-radius,halfWidth);
    shape.lineTo(-halfLength+radius,halfWidth);
    shape.quadraticCurveTo(-halfLength,halfWidth,-halfLength,halfWidth-radius);
    shape.lineTo(-halfLength,-halfWidth+radius);
    shape.quadraticCurveTo(-halfLength,-halfWidth,-halfLength+radius,-halfWidth);
    const geo=new T.ExtrudeGeometry(shape,{depth:height,bevelEnabled:true,
      bevelThickness:.006,bevelSize:.006,bevelSegments:2,curveSegments:8});
    const part=new T.Mesh(geo,material);
    part.rotation.x=-Math.PI/2;part.position.set(x,y,z);
    part.castShadow=part.receiveShadow=true;parent.add(part);
    return part;
  }
  const porcelain=mat(0xcbd4dc,{metalness:.42,roughness:.34});
  const carbon=mat(0x22262c,{metalness:.32,roughness:.53});
  const signalCyan=mat(0xaffbff,{emissive:0x64edff,emissiveIntensity:1.65});
  const signalAmber=mat(0xffc16a,{emissive:0xff7b1a,emissiveIntensity:1.45});
  const shadowCanvas=document.createElement('canvas');
  shadowCanvas.width=shadowCanvas.height=128;
  const shadowContext=shadowCanvas.getContext('2d');
  const shading=shadowContext.createRadialGradient(64,64,10,64,64,64);
  shading.addColorStop(0,'rgba(14,15,19,.60)');
  shading.addColorStop(.55,'rgba(14,15,19,.33)');
  shading.addColorStop(1,'rgba(14,15,19,0)');
  shadowContext.fillStyle=shading;shadowContext.fillRect(0,0,128,128);
  const shadowTexture=new T.CanvasTexture(shadowCanvas);
  function deliveryRobot(group) {
    const contactShadow=new T.Mesh(new T.PlaneGeometry(.92,.69),new T.MeshBasicMaterial({
      map:shadowTexture,transparent:true,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-2
    }));
    contactShadow.rotation.x=-Math.PI/2;contactShadow.position.y=.005;group.add(contactShadow);
    shellPart(group,.55,.35,.096,.055,carbon,0,.154,0);
    shellPart(group,.55,.35,.128,.055,porcelain,0,.252,0);
    shellPart(group,.47,.30,.099,.041,carbon,-.016,.385,0);
    cube(group,.389,.078,.24,mat(0x0e151f),-.024,.416,0);
    const parcel=cube(group,.20,.064,.15,mat(0xb78556),-.03,.448,0);
    parcel.name='competition-parcel';
    cube(parcel,.026,.004,.15,mat(0xd4b084),0,.034,0,false);
    const hatch=new T.Group();hatch.name='competition-hatch';
    hatch.position.set(-.235,.485,0);group.add(hatch);
    shellPart(hatch,.456,.30,.022,.041,porcelain,.225,0,0);
    cyl(hatch,.053,.062,.047,carbon,.13,.051,0);
    cyl(hatch,.022,.022,.008,signalCyan,.13,.079,0);
    for(const side of [-1,1]){
      cube(group,.032,.018,.043,signalCyan,.266,.256,side*.115);
      cube(group,.032,.026,.035,signalAmber,-.262,.247,side*.108);
      const wheel=new T.Group();wheel.position.set(0,.12,side*.19);
      wheel.name=side<0?'drive-left':'drive-right';group.add(wheel);
      cyl(wheel,.12,.12,.06,rubber,0,0,0,[Math.PI/2,0,0]);
      cyl(wheel,.069,.069,.065,panelSteel,0,0,0,[Math.PI/2,0,0]);
      for(let k=0;k<6;k++){
        const a=k*Math.PI/3;
        cyl(wheel,.009,.009,.006,carbon,.044*Math.cos(a),.044*Math.sin(a),side*.034,[Math.PI/2,0,0]);
      }
    }
    for(const x of [-.23,.23])cyl(group,.075,.075,.03,rubber,x,.075,0,[Math.PI/2,0,0]);
    cube(group,.027,.048,.13,carbon,.282,.206,0);
    cube(group,.029,.009,.10,signalCyan,.292,.210,0,false);
    const badge=signText(group,'CDR–01',0,.318,.182,.22);
    badge.rotation.set(0,0,0);
  }
  function makeRobot(profile){
    if(robot){scene.remove(robot);robot.traverse(o=>{if(o.isMesh&&!o.userData.sharedCad){o.geometry.dispose();}});}
    const g=new T.Group(),compact=profile==='tb3'||profile==='tb4';
    const six=profile==='six',mec=profile==='mecanum',rover=profile==='clearpath',low=profile==='palash';
    const basecolor=mat(profile==='six'?0xefa85e:rover?0xcaae77:compact?0x2d697e:0x62c9bb,
      {metalness:.35,roughness:.45});
    const bodyW=compact?.56:(rover?1.25:1.00),bodyD=compact?.48:(rover?.83:.68);
    const height=compact?.25:low?.23:.36;
    if(profile==='cdr'){deliveryRobot(g);}
    else if(compact){
      cyl(g,.35,.35,.19,basecolor,0,.26,0);
      cyl(g,.27,.27,.07,dark,0,.4,0);
      cyl(g,.17,.17,.06,cyan,0,.46,0);
    }else{
      const driveFrame=cube(g,bodyW,.12,bodyD,dark,0,.28,0);
      driveFrame.name='primitive-drive-frame';
      const placeholderShell=cube(g,bodyW*.94,height,bodyD*.92,basecolor,0,.38+height*.4,0);
      placeholderShell.name='primitive-chassis-body';
      cube(g,bodyW*.68,.19,bodyD*.78,dark,-.02,.38+height+.05,0);
      cube(g,bodyW*.63,.21,bodyD*.72,mat(0xe7edf0),-.02,.53+height,0);
      cube(g,.05,.16,.38,glass,bodyW*.47,.48+height,0);
      // Visible service hatch
      cube(g,.24,.02,.18,mat(0x608695),-.2,.65+height,0);
      for(const z of [-bodyD*.32,bodyD*.32]) {
        cube(g,.12,.08,.10,cyan,bodyW*.48,.44,z);
      }
    }
    const wxs=six?[-.35,0,.35]:[-.32,.32];
    if(profile!=='cdr')for(const x of wxs){
      for(const side of [-1,1]){
        const z=side*(bodyD*.5+.045);
        const wheel=cyl(g,compact?.115:rover?.23:.17,compact?.115:rover?.23:.17,.10,rubber,
          x,.19,z,[Math.PI/2,0,0]);
        cyl(g,.055,.055,.115,mat(0x95a9ab),x,.19,z,[Math.PI/2,0,0]);
        if(mec) for(let i=0;i<7;i++) {
          const angle=2*Math.PI*i/7;
          sphere(g,.043,mat(0x9a9da5),x+.17*Math.cos(angle),.19+.17*Math.sin(angle),z);
        }
        wheel.name='wheel';
      }
    }
    if(profile==='cdr'){ /* The metric body already includes its sensor head. */ }
    else if(compact){
      cyl(g,.03,.03,.42,mat(0xaac8ce),0,.64,0);
      cyl(g,.16,.16,.055,dark,0,.88,0);
    }else{
      cyl(g,.035,.04,.19,dark,-.30,.83+height,0);
      cyl(g,.16,.16,.07,mat(0x202d36),-.30,.96+height,0);
      cyl(g,.12,.12,.022,cyan,-.30,1.01+height,0);
      cube(g,.14,.13,.17,glass,bodyW*.32,.76+height,0);
    }
    // This is a visual silhouette only. Physics in recorded trace is always CDR-01.
    scene.add(g);robot=g;robot.position.set(lastX,0,-lastY);
    if(previewRobot)previewScene.remove(previewRobot);
    previewRobot=g.clone(true);
    previewRobot.position.set(0,0,0);
    previewScene.add(previewRobot);
    const label=document.getElementById('inspector-model');
    if(label)label.textContent=(nav[profile]||nav.cdr)[0].replace(' concept','');
    window.dispatchEvent(new CustomEvent('cdr:robot-model',{detail:{profile,robot:g,preview:previewRobot}}));
  }
  function trajectory(run,time){
    if(!run||!run.frames?.length)return null;
    const frames=run.frames;
    if(time<=frames[0].time_s)return {p:frames[0],next:frames[Math.min(1,frames.length-1)]};
    if(time>=frames[frames.length-1].time_s)return {p:frames[frames.length-1],next:null};
    let lo=0,hi=frames.length-1;
    while(lo+1<hi){const md=(lo+hi)>>1;if(frames[md].time_s<=time)lo=md;else hi=md;}
    const a=frames[lo],b=frames[hi],dt=b.time_s-a.time_s,amount=dt>0?Math.max(0,Math.min(1,(time-a.time_s)/dt)):0;
    const lerp=(x,y)=>x+(y-x)*amount;
    const deltaYaw=Math.atan2(Math.sin(b.yaw_rad-a.yaw_rad),Math.cos(b.yaw_rad-a.yaw_rad));
    return {p:{...a,x_m:lerp(a.x_m,b.x_m),y_m:lerp(a.y_m,b.y_m),
      z_m:lerp(a.z_m||0,b.z_m||0),
      yaw_rad:a.yaw_rad+deltaYaw*amount,speed_mps:lerp(a.speed_mps,b.speed_mps),
      wheel_angle_rad:a.wheel_angle_rad?.map((angle,i)=>lerp(angle,b.wheel_angle_rad[i]))},next:b};
  }
  let lastPathTime=-1, lastPathRun=null;
  function updateRoutes(){
    if(lastPathRun===lastRun && Math.abs(lastPathTime-playbackTime)<0.35)return;
    lastPathRun=lastRun;lastPathTime=playbackTime;
    pathGroup.traverse(item=>{
      if(item.isMesh || item.isLine){
        item.geometry?.dispose();
        if(Array.isArray(item.material))item.material.forEach(m=>m.dispose());
        else item.material?.dispose();
      }
    });
    pathGroup.clear();
    if(!lastRun)return;
    for(let i=0;i<lastRun.routes.length;i++){
      const r=lastRun.routes[i];
      if(r.time_s>playbackTime)continue;
      const pts=r.points.map(p=>[p[0],.08+i*.002,-p[1]]);
      const old=i!==lastRun.routes.length-1 && lastRun.routes.some((q,j)=>j>i&&q.time_s<=playbackTime);
      line(pathGroup,pts,old?0x6b8f9b:0x57f4bc);
    }
    const trail=lastRun.frames.filter(f=>f.time_s<=playbackTime).map(f=>[f.x_m,.10,-f.y_m]);
    if(trail.length>1)line(pathGroup,trail,0xf8e2ac);
    if(lastRun.events.some(e=>e.state==='REPLANNING'&&e.time_s<=playbackTime)){
      for(const [i,j] of lastRun.closure_cells){
        cube(pathGroup,.48,.09,.48,mat(0xe5a16d,{transparent:true,opacity:.72}),
          i*.5+.25,.12,-(j*.5+.25),false);
      }
    }
  }
  function applyPose(p,time) {
    const dx=p.x_m-lastX,dy=p.y_m-lastY;
    if(Number.isFinite(p.yaw_rad))robot.rotation.y=p.yaw_rad;
    else if(Math.hypot(dx,dy)>.006)robot.rotation.y=Math.atan2(dy,dx);
    robot.position.set(p.x_m,p.z_m||0,-p.y_m);
    lastX=p.x_m;lastY=p.y_m;
    for(const [i,name] of ['drive-left','drive-right'].entries()){
      const wheel=robot.getObjectByName(name);
      if(wheel)wheel.rotation.z=-(p.wheel_angle_rad?.[i]||0);
    }
    const opened=!recording&&lastRun?.events.find(e=>e.state==='HANDOVER_OPEN'&&e.time_s<=time);
    const hatch=robot.getObjectByName('competition-hatch');
    const parcel=robot.getObjectByName('competition-parcel');
    if(hatch){
      const delta=opened?time-opened.time_s:0;
      hatch.rotation.z=1.35*Math.max(0,Math.min(1,delta/.7,(3-delta)/.7));
    }
    if(parcel)parcel.visible=!recording&&(!opened||time-opened.time_s<1.5);
    if(stageReadout){
      const label=stageReadout.querySelector('strong');
      label.textContent=recording?'Gazebo · world pose':({OUTBOUND:'En route',HANDOVER_OPEN:'Parcel handover',RETURNING:'Returning to dock',
        DOCKED:'Docked',PAUSED_SAFE:'Stopped',AWAITING_HANDOVER:'Awaiting authorization'})[p.phase]||'Mission ready';
      stageReadout.querySelector('span').textContent=Number(p.speed_mps||0).toFixed(2)+' m/s · CDR-01';
    }
  }
  function closeRecording(){
    recordingRequest++;
    if(!recording)return;
    recording=null;physicsTimeline.hidden=true;
    physicsButton.textContent='Replay Gazebo recording';
    physicsStatus.textContent='';
    status.textContent='INTERACTIVE 3D — KINEMATIC REPLAY / NOT GAZEBO';
    syncReplay();
  }
  physicsButton.addEventListener('click',async()=>{
    if(recording){closeRecording();return;}
    const request=++recordingRequest;
    const world=worldSelect.value;
    physicsStatus.textContent='Loading recorded world pose…';
    try{
      const response=await fetch('/api/competition-gazebo?'+new URLSearchParams({world}));
      const run=await response.json();
      if(!response.ok)throw new Error(run.error);
      if(request!==recordingRequest)return;
      view3d.click();
      modelSelect.value='cdr';updateProfileLink();makeRobot('cdr');
      document.querySelector('[data-camera="cinematic"]').click();
      recording=run;recordingStart=performance.now();recordingTime=0;
      physicsTimeline.max=run.duration_sim_s;physicsTimeline.value=0;physicsTimeline.hidden=false;
      physicsButton.textContent='Return to modeled mission';
      physicsStatus.textContent=`World-pose travel ${run.metrics.world_pose_travel_m} m · odometry RMSE ${run.metrics.position_odometry_rmse_m} m`;
      if(run.actions_run_id)physicsStatus.textContent+=` · GitHub run ${run.actions_run_id}`;
      status.textContent='RECORDED GAZEBO HARMONIC · WORLD POSE';
      window.dispatchEvent(new Event('cdr:physics-replay'));
    }catch(error){
      if(request===recordingRequest)physicsStatus.textContent=error.message;
    }
  });
  physicsTimeline.addEventListener('input',()=>{
    if(!recording)return;
    recordingStart=null;recordingTime=Number(physicsTimeline.value);cameraSnap=true;
  });
  function syncReplay(event) {
    if(event?.detail?.run)lastRun=event.detail.run;
    if(event?.detail?.time!==undefined){
      if(Math.abs(event.detail.time-playbackTime)>2.5)cameraSnap=true;
      playbackTime=event.detail.time;
    }
    if(recording)return;
    const o=trajectory(lastRun,playbackTime);
    if(o&&robot)applyPose(o.p,playbackTime);
    updateRoutes();
  }
  let sceneReady=false;
  function finish3d() {
    const data=window.__cdrReplayState?.map;
    if(!data){setTimeout(finish3d,80);return;}
    constructEnvironment(data);makeRobot(modelSelect.value);
    syncReplay({detail:{run:window.__cdrReplayState.run,time:window.__cdrReplayState.time}});
    sceneReady=true;setPose();refreshSize();
  }
  function refreshSize(){
    const w=Math.max(root.clientWidth,1),h=Math.max(root.clientHeight,1);
    if(w<10||h<10)return;
    const aspect=w/h;
    if(Math.abs(camera.aspect-aspect)>.002||renderer.domElement.width<2){
      camera.aspect=aspect;camera.updateProjectionMatrix();
    }
    renderer.setSize(w,h,false);
  }
  let lastGpuFrame=0;
  function render(timestamp) {
    requestAnimationFrame(render);
    if(!sceneReady||root.hidden)return;
    // Cap GPU work to ~30 fps. Browser screenshots and low-end devices must not
    // burn CPU on unlimited shadowed render passes.
    if(timestamp-lastGpuFrame<32)return;
    lastGpuFrame=timestamp;
    refreshSize();
    if(recording&&robot){
      if(recordingStart!==null)recordingTime=Math.min(recording.duration_sim_s,Math.max(0,(timestamp-recordingStart)/1000));
      physicsTimeline.value=recordingTime;
      const pose=trajectory(recording,recordingTime);
      if(pose)applyPose(pose.p,recordingTime);
    }
    stage.classList.toggle('competition-camera',cameraMode==='cinematic');
    if(cameraMode==='cinematic'&&robot){
      const heading=robot.rotation.y;
      const direction=new T.Vector3(Math.cos(heading),0,-Math.sin(heading));
      const side=new T.Vector3(-direction.z,0,direction.x);
      const focus=robot.position.clone().addScaledVector(direction,.17);focus.y=robot.position.y+.32;
      const bounds=map.buildings.concat((map.fixtures||[]).map(f=>f.footprint_m));
      const options=[[1.48,1.12],[1.48,-1.12],[-1.48,1.12],[-1.48,-1.12],[.15,.86],[.15,-.86]];
      const desired=robot.position.clone();
      let clear=false;
      for(const [along,across] of options){
        desired.copy(robot.position).addScaledVector(direction,along).addScaledVector(side,across);
        desired.x=T.MathUtils.clamp(desired.x,.24,31.76);
        desired.z=T.MathUtils.clamp(desired.z,-19.76,-.24);
        desired.y=robot.position.y+.77;
        // Cast a short sight line against the same footprints used by the planner.
        clear=true;
        for(let t=1;t<=12&&clear;t++){
          const x=focus.x+(desired.x-focus.x)*t/12,y=-(focus.z+(desired.z-focus.z)*t/12);
          clear=!bounds.some(([x0,y0,x1,y1])=>x>=x0-.10&&x<=x1+.10&&y>=y0-.10&&y<=y1+.10);
        }
        if(clear)break;
      }
      if(!clear)desired.set(robot.position.x+direction.x*.35,robot.position.y+1.9,robot.position.z+direction.z*.35);
      if(cameraSnap||camera.position.distanceTo(desired)>1.45){
        camera.position.copy(desired);target.copy(focus);cameraSnap=false;
      }else{
        camera.position.lerp(desired,.20);target.lerp(focus,.24);
      }
      camera.lookAt(target);
    }else if(cameraMode==='follow'&&robot){
      // Keep the camera almost vertically above the robot. Buildings must not
      // hide the tracked vehicle during a handover or final approach.
      const focus=new T.Vector3(robot.position.x,.34,robot.position.z);
      target.lerp(focus,.19);
      camera.position.lerp(new T.Vector3(target.x+1.45,target.y+7.8,target.z+1.60),.20);
      camera.lookAt(target);
    }else{
      if(cameraMode==='orbit')target.lerp(new T.Vector3(16,0,-10),.02);
      if(cameraMode!=='top')setPose();
    }
    renderer.setViewport(0,0,root.clientWidth,root.clientHeight);
    pathGroup.visible=!recording&&cameraMode!=='cinematic';
    renderer.render(scene,camera);
    // Dedicated robot model inspector: the robot remains visible independently
    // of whether buildings would occlude the main world camera.
    if(previewRobot&&cameraMode!=='cinematic') {
      previewRobot.rotation.y=timestamp*.00026;
      const w=root.clientWidth,h=root.clientHeight;
      const side=Math.min(w<490?120:164,Math.floor(w*.32),Math.floor(h*.44));
      const gap=12;
      const x=w-side-gap,y=h-side-gap;
      previewCamera.aspect=1;previewCamera.updateProjectionMatrix();
      renderer.setScissorTest(true);
      renderer.setViewport(x,y,side,side);
      renderer.setScissor(x,y,side,side);
      renderer.render(previewScene,previewCamera);
      renderer.setScissorTest(false);
      renderer.setViewport(0,0,w,h);
    }
  }
  let pointerStart=null,pointerMoveDistance=0;
  const raycaster=new T.Raycaster();
  const groundPlane=new T.Plane(new T.Vector3(0,1,0),0);
  const groundHit=new T.Vector3();
  renderer.domElement.addEventListener('pointerdown',e=>{
    dragging=true;pointerStart=[e.clientX,e.clientY];pointerMoveDistance=0;
    oldX=e.clientX;oldY=e.clientY;renderer.domElement.setPointerCapture(e.pointerId);
  });
  renderer.domElement.addEventListener('pointermove',e=>{
    if(!dragging)return;
    const dx=e.clientX-oldX,dy=e.clientY-oldY;oldX=e.clientX;oldY=e.clientY;
    pointerMoveDistance+=Math.hypot(dx,dy);
    orbitAz-=dx*.007;orbitElevation=Math.max(.18,Math.min(1.43,orbitElevation+dy*.005));
    if(cameraMode==='top')cameraMode='orbit';
  });
  renderer.domElement.addEventListener('pointerup',e=>{
    dragging=false;
    if(!map||!pointerStart||pointerMoveDistance>7){pointerStart=null;return;}
    const rect=renderer.domElement.getBoundingClientRect();
    const ndc=new T.Vector2(((e.clientX-rect.left)/rect.width)*2-1,
      -((e.clientY-rect.top)/rect.height)*2+1);
    pointerStart=null;
    raycaster.setFromCamera(ndc,camera);
    if(!raycaster.ray.intersectPlane(groundPlane,groundHit))return;
    const goal=Object.entries(map.stops).filter(([name])=>name!=='depot')
      .map(([name,xy])=>({name,dist:Math.hypot(groundHit.x-xy[0],-groundHit.z-xy[1])}))
      .sort((a,b)=>a.dist-b.dist)[0];
    if(goal&&goal.dist<1.05){
      const picker=document.getElementById('destination');
      picker.value=goal.name;
      document.getElementById('run').click();
    }
  });
  renderer.domElement.addEventListener('wheel',e=>{
    e.preventDefault();orbitRadius=Math.max(9,Math.min(75,orbitRadius+e.deltaY*.036));
  },{passive:false});
  for(const btn of document.querySelectorAll('[data-camera]')){
    btn.addEventListener('click',()=>{
      const mode=btn.dataset.camera;
      cameraMode=mode;
      if(mode==='cinematic'){cameraSnap=true;}
      else if(mode==='top'){
        target.set(16,0,-10);camera.position.set(16,45,-10.01);camera.lookAt(target);
      }else if(mode==='follow'){orbitRadius=9;orbitElevation=1.14;orbitAz=.55;}
      else if(mode==='street'){orbitRadius=29;orbitElevation=.26;orbitAz=.56;target.set(16,.75,-10);}
      else{orbitRadius=root.clientWidth<650?40:29;orbitElevation=.69;orbitAz=.82;target.set(16,0,-10);}
      for(const b of document.querySelectorAll('[data-camera]'))b.classList.toggle('active',b===btn);
    });
  }
  function show3d(value){
    root.hidden=!value;canvas2d.hidden=value;
    view3d.setAttribute('aria-pressed',String(value));
    view2d.setAttribute('aria-pressed',String(!value));
    stage.classList.toggle('show3d',value);
    if(value)refreshSize();
  }
  view3d.addEventListener('click',()=>show3d(true));
  view2d.addEventListener('click',()=>{closeRecording();show3d(false);});
  document.getElementById('view-garden').addEventListener('click',closeRecording);
  document.getElementById('play').addEventListener('click',closeRecording);
  modelSelect.addEventListener('change',()=>{
    closeRecording();updateProfileLink();makeRobot(modelSelect.value);syncReplay();
  });
  // The map and its selected world are always supplied by the Python planner
  // through /api/map?world=...; never rebuild a different visual theme on stale data.
  window.addEventListener('cdr:world-map',event=>{
    closeRecording();physicsStatus.textContent='';
    constructEnvironment(event.detail.map);
    lastRun=null;playbackTime=0;lastPathRun=null;
    pathGroup.clear();syncReplay({detail:{time:0}});
  });
  window.addEventListener('cdr:replay',event=>{closeRecording();syncReplay(event);});
  window.addEventListener('cdr:frame',syncReplay);
  window.addEventListener('resize',refreshSize);
  window.CDR3D=Object.freeze({THREE:T,scene,environment,renderer,getRobot:()=>robot,getPreview:()=>previewRobot,getCamera:()=>camera,getModel:()=>modelSelect.value,getWorld:()=>worldSelect.value});
  updateProfileLink();finish3d();requestAnimationFrame(render);
  if(competition){
    document.querySelector('[data-camera="orbit"]').classList.remove('active');
    document.querySelector('[data-camera="cinematic"]').classList.add('active');
  }
  show3d(true);
})();
