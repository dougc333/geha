export type BoxKind='table'|'figure';export type BBox=[number,number,number,number];
export interface ReviewBox{id:string;kind:BoxKind;bbox:BBox;evidence:string;detector?:string}
export interface PageSummary{page:number;width:number;height:number;boxes:number;approved:boolean}
export interface DocumentSummary{id:string;title:string;pages:number;page_summaries:PageSummary[]}
export interface PageState{document:string;page:number;width:number;height:number;revision:number;approved:boolean;boxes:ReviewBox[];source:string}
