/** Receipt facts shared by bookings made before the move (versions 1 and 2, RD-69) and format 3 (`facts_version` 2), and
 * the policy's payment readiness. Since 073 only format 3 policies are booked (protocol.mjs), so the version 1/2 policy
 * checks that lived here were removed (rule 8.5). */
const object=value=>value && typeof value==='object' && !Array.isArray(value);
const text=(value,max)=>typeof value==='string' && value.trim().length>0 && value.length<=max && !/[\u0000-\u001f\u007f]/.test(value);
export const resourceId=value=>typeof value==='string' && /^[a-z0-9][a-z0-9-]{0,79}$/.test(value);
export const v2FactKeys=['facts_version','resource_id','resource_name','payment_method','amount_due_paise','location','display_duration'];
export const isV2=value=>value?.facts_version===2;
export function validLocation(value){
 if(!object(value) || Object.keys(value).sort().join(',')!=='address,maps_url,name' || !text(value.name,150) || !text(value.address,500) || !text(value.maps_url,2048))return false;
 try{const url=new URL(value.maps_url);return url.protocol==='https:' && !url.username && !url.password && (!url.port||url.port==='443');}catch{return false;}
}
export const paymentAvailable=(data,method)=>data?.payment_availability?.[method]?.available===true;
export function validV2Facts(r){
 if(!isV2(r))return !v2FactKeys.some(k=>Object.hasOwn(r,k));
 if(!['google_meet','internal','in_person'].includes(r.meeting_mode)||!v2FactKeys.every(k=>Object.hasOwn(r,k)) || !resourceId(r.resource_id)||!text(r.resource_name,150)
  || !['online','at_clinic'].includes(r.payment_method)||!Number.isSafeInteger(r.amount_due_paise)||r.amount_due_paise<0||r.amount_due_paise>r.amount_paise
  || typeof r.display_duration!=='boolean'||!(r.location===null||validLocation(r.location)))return false;
 if(r.meeting_mode==='in_person'&&(!validLocation(r.location)||r.meet_url!==null))return false;
 if(r.payment_method==='at_clinic')return r.meeting_mode==='in_person'&&['confirmed','cancelled'].includes(r.appointment_state)
  &&r.order_state==='not_required'&&r.payment_state==='due_at_clinic'&&r.captured_paise===0&&r.refunded_paise===0
  &&r.amount_due_paise===(r.appointment_state==='cancelled'?0:r.amount_paise);
 return r.order_state!=='not_required'&&r.payment_state!=='due_at_clinic';
}
export const showDuration=r=>!isV2(r)||r.display_duration;
export const locationLabel=r=>r.location?r.location.name+' — '+r.location.address:'';
