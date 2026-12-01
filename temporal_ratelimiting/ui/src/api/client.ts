export class ApiError extends Error{constructor(message:string,public status:number){super(message)}}
export async function api<T>(path:string,options?:RequestInit):Promise<T>{const response=await fetch(path,{cache:'no-store',...options});if(!response.ok){const body=await response.json().catch(()=>({}));throw new ApiError(body.detail||`Request failed (${response.status})`,response.status)}return response.json() as Promise<T>}
export const artifact=(path:string)=>'/artifacts/'+path.split('/').map(encodeURIComponent).join('/');
