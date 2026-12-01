import type {PropsWithChildren,ReactNode} from 'react';import './ViewerPanel.css';
interface Props extends PropsWithChildren{title:string;zoom?:number;onZoom?:(delta:number)=>void;actions?:ReactNode}
export function ViewerPanel({title,zoom,onZoom,actions,children}:Props){return <section className="viewer-panel"><header><h2>{title}</h2><div>{onZoom&&<><button onClick={()=>onZoom(-15)}>−</button><span>{zoom}%</span><button onClick={()=>onZoom(15)}>+</button></>}{actions}</div></header><div className="viewer-body">{children}</div></section>}
