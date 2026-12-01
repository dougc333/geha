import type {PointerEvent as ReactPointerEvent} from 'react';import type {BBox,BoxKind,ReviewBox} from '../types/review';
export const normalize=(a:[number,number],b:[number,number]):BBox=>[Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])];
export function pagePoint(event:ReactPointerEvent,element:HTMLElement,width:number,height:number):[number,number]{const frame=element.getBoundingClientRect();return [Math.min(width,Math.max(0,width*(event.clientX-frame.left)/frame.width)),Math.min(height,Math.max(0,height*(event.clientY-frame.top)/frame.height))]}
export const styleFor=(box:BBox,width:number,height:number)=>({left:`${box[0]/width*100}%`,top:`${box[1]/height*100}%`,width:`${(box[2]-box[0])/width*100}%`,height:`${(box[3]-box[1])/height*100}%`});
export const createBox=(kind:BoxKind,bbox:BBox):ReviewBox=>({id:`${kind}-${crypto.randomUUID().replaceAll('-','')}`,kind,bbox,evidence:'manual',detector:'Manual'});
