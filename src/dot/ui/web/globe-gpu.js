// All geographic geometry is static. Animation only updates transforms and uniforms.
function globeRenderer(canvas, land, grid, arcs, spikes) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({canvas, alpha:true, antialias:true, powerPreference:"low-power"});
  } catch {
    return null;
  }
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
  const scene = new THREE.Scene(), earth = new THREE.Group();
  const camera = new THREE.OrthographicCamera(-1,1,1,-1,0.1,10);
  camera.position.z = 4;
  scene.add(earth);
  earth.add(new THREE.Mesh(new THREE.SphereGeometry(0.997,96,64),
    new THREE.MeshBasicMaterial({color:0x090c0c})));
  const points = new THREE.PointsMaterial({color:0xbac0bb,size:1.6,sizeAttenuation:false});
  earth.add(new THREE.Points(new THREE.BufferGeometry().setFromPoints(land), points));
  function segments(paths, color) {
    const vertices = [];
    for (const path of paths)
      for (let i=1;i<path.length;i++) vertices.push(path[i-1],path[i]);
    return new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(vertices),
      new THREE.LineBasicMaterial({color}));
  }
  earth.add(segments(grid,0x383d3d), segments(arcs,0x9e5142));
  const bursts = segments(spikes,0xe6a147);
  earth.add(bursts);
  const ring = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(
    Array.from({length:120},(_,i)=>new THREE.Vector3(1.12*Math.cos(i*Math.PI/60),1.12*Math.sin(i*Math.PI/60),0))),
    new THREE.LineBasicMaterial({color:0xb97a41}));
  scene.add(ring);
  let radius=1;
  return {
    resize(w,h) {
      if (!w || !h) return;
      radius=Math.min(w*0.425,h*0.421);
      camera.left=-w/(2*radius); camera.right=-camera.left;
      camera.top=h/(2*radius); camera.bottom=-camera.top;
      camera.updateProjectionMatrix(); renderer.setSize(w,h,false);
      points.size=Math.max(1,radius*0.007);
    },
    draw(angle,phase,amplitude,state) {
      earth.rotation.set(0.21,angle,-0.09,"ZXY");
      earth.scale.setScalar(state==="Listening"?1+0.024*amplitude:1);
      const attr=bursts.geometry.attributes.position;
      const gain=state==="Speaking"?1+amplitude*2:1;
      spikes.forEach(([start,end],i)=>attr.setXYZ(i*2+1,
        start.x+(end.x-start.x)*gain,start.y+(end.y-start.y)*gain,start.z+(end.z-start.z)*gain));
      attr.needsUpdate=true;
      ring.visible=state==="Thinking"; ring.rotation.set(1.2,0,phase*0.7,"ZXY");
      renderer.render(scene,camera);
    }
  };
}
