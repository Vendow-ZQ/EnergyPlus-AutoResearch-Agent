export function outageChart(canvas, readout) {
  const ctx = canvas.getContext("2d");
  const style = getComputedStyle(canvas);
  const color = token => style.getPropertyValue(token).trim();
  const colors = {
    baseline: color("--chart-baseline"),
    candidate: color("--accent"),
    threshold: color("--chart-threshold"),
    excess: color("--chart-excess"),
    ink: color("--muted"),
    grid: color("--line"),
    pre: color("--soft"),
    outage: color("--chart-outage"),
    post: color("--chart-recovery"),
  };
  let series, labels, layout, cursor = null;

  function line(points, color, dash=[], width=1) {
    ctx.beginPath();
    ctx.moveTo(...points[0]);
    for (const point of points.slice(1)) ctx.lineTo(...point);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.setLineDash(dash);
    ctx.stroke();
  }

  function draw() {
    const {width,height} = canvas.getBoundingClientRect();
    if (!series || !width || !height) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width*scale);
    canvas.height = Math.round(height*scale);
    ctx.setTransform(scale,0,0,scale,0,0);

    const {baseline,candidate,threshold_c:threshold,start_hour:start,restore_hour:restore,
      end_hour:end,interval_minutes:interval} = series;
    const all = candidate ? [...baseline,...candidate] : [...baseline];
    if (threshold != null) all.push(threshold);
    const low = Math.min(...all), high = Math.max(...all);
    const tick = Math.max(1,Math.ceil((high-low)/5));
    const bottom = Math.floor((low-0.2)/tick)*tick, top = Math.ceil((high+0.2)/tick)*tick;
    const frame = {left:35,right:width-13,top:27,bottom:height-41};
    const x = hour=>frame.left+(hour-start)/(end-start)*(frame.right-frame.left);
    const y = value=>frame.bottom-(value-bottom)/(top-bottom)*(frame.bottom-frame.top);
    const step = interval/60;
    layout = frame;

    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    for (const [from,to,phase,color] of [[start,0,labels.pre,colors.pre],
                                       [0,restore,labels.outage,colors.outage],
                                       [restore,end,labels.post,colors.post]]) {
      const left = x(from), right = x(to);
      ctx.fillStyle = color;
      ctx.fillRect(left,frame.top,right-left,frame.bottom-frame.top);
      ctx.fillStyle = colors.ink;
      ctx.textAlign = "center";
      if (ctx.measureText(phase).width+4 <= right-left) ctx.fillText(phase,(left+right)/2,frame.top-11);
    }
    for (let value=bottom; value<=top; value+=tick) {
      ctx.textAlign = "right";
      ctx.fillStyle = colors.ink;
      ctx.fillText(String(value),frame.left-6,y(value));
      line([[frame.left,y(value)],[frame.right,y(value)]],colors.grid);
    }
    for (const hour of [0,restore]) {
      line([[x(hour),frame.top],[x(hour),frame.bottom]],colors.threshold,[3,4]);
    }
    if (threshold != null) {
      const startIndex = Math.round(-start/step), stopIndex = Math.round((restore-start)/step);
      const highlighted = candidate || baseline;
      ctx.beginPath();
      for (let i=startIndex; i<stopIndex; i++) {
        if (highlighted[i] > threshold) {
          const left = x(start+i*step), right = x(start+(i+1)*step);
          ctx.rect(left,y(highlighted[i]),right-left,y(threshold)-y(highlighted[i]));
        }
      }
      ctx.fillStyle = colors.excess;
      ctx.fill();
      line([[frame.left,y(threshold)],[frame.right,y(threshold)]],colors.threshold,[4,4]);
    }
    for (const [values,color,dash] of [[baseline,colors.baseline,[5,4]],[candidate,colors.candidate,[]]]) {
      if (!values) continue;
      const points = values.map((value,i)=>[x(start+(i+0.5)*step),y(value)]);
      points.unshift([frame.left,points[0][1]]);
      points.push([frame.right,points.at(-1)[1]]);
      line(points,color,dash,2);
    }
    ctx.fillStyle = colors.ink;
    for (const hour of [start,0,restore,end]) {
      ctx.textAlign = hour === start ? "left" : hour === end ? "right" : "center";
      ctx.fillText(String(hour),x(hour),frame.bottom+11);
    }
    ctx.textAlign = "center";
    ctx.fillText(labels.axis,(frame.left+frame.right)/2,height-10);
    ctx.textAlign = "left";
    ctx.fillText("°C",5,13);
    if (cursor != null) {
      const hour = start+(cursor+0.5)*step;
      line([[x(hour),frame.top],[x(hour),frame.bottom]],colors.ink,[2,3]);
      for (const [value,color] of [[baseline[cursor],colors.baseline],[candidate?.[cursor],colors.candidate]]) {
        if (value == null) continue;
        ctx.beginPath();
        ctx.arc(x(hour),y(value),3.6,0,Math.PI*2);
        ctx.fillStyle = color;
        ctx.fill();
      }
    }
  }

  function updateCursor(index) {
    if (!series || cursor === index) return;
    cursor = index;
    readout.textContent = index == null ? labels.resolution :
      labels.reading(series.start_hour+index*series.interval_minutes/60,series.baseline[index],series.candidate?.[index]);
    draw();
  }

  canvas.addEventListener("pointermove",event=>{
    if (!series || !layout) return;
    const {left,right} = layout;
    const px = event.clientX-canvas.getBoundingClientRect().left;
    const index = Math.floor((px-left)/(right-left)*series.baseline.length);
    updateCursor(px < left || px > right ? null : Math.min(index,series.baseline.length-1));
  });
  canvas.addEventListener("pointerleave",()=>updateCursor(null));
  canvas.addEventListener("blur",()=>updateCursor(null));
  canvas.addEventListener("keydown",event=>{
    if (!series || !["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
    event.preventDefault();
    const last = series.baseline.length-1;
    const step = event.key === "ArrowLeft" ? -1 : 1;
    const index = event.key === "Home" ? 0 : event.key === "End" ? last : (cursor ?? -1)+step;
    updateCursor(Math.max(0,Math.min(last,index)));
  });
  new ResizeObserver(draw).observe(canvas);
  return (values,copy)=>{
    series = values;
    labels = copy;
    cursor = null;
    readout.textContent = labels.resolution;
    draw();
  };
}
