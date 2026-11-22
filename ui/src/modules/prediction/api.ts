/** 本域API适配入口；沿用真实后台，通用HTTP只负责传输与超时。 */
import {api as request} from '../../shared/services/http';
export const api=(path:string,body?:unknown)=>request(path,body);
export {type Row,states,roles,fmt,pct,timestamp} from '../../shared/services/http';
