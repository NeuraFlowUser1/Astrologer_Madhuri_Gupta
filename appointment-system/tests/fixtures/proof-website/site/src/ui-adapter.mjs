/** The thin adapter of docs/examples/booking-ui-adapter.mjs, for the proof website: the website's own React and React
 * Aria primitives, the package's date and time controls, receipt facts and lookup, and the PDF tools loaded only on a
 * deliberate document request. */
import * as React from 'react';
import {DatePicker,TimeField,DateInput,DateSegment,Label,Group,Button,Popover,Dialog,Calendar,
 CalendarGrid,CalendarCell,Heading,Text,FieldError,I18nProvider} from 'react-aria-components';
import {parseDate,parseTime,Time} from '@internationalized/date';
import {createDateTimeFields} from '../../appointment-system/browser/booking/date-time-fields.mjs';
import {createBookingDetailsFields} from '../../appointment-system/browser/booking/booking-details-fields.mjs';
import {createReceiptFields,createReceiptFacts} from '../../appointment-system/browser/booking/receipt-fields.mjs';
import {createVerificationFields} from '../../appointment-system/browser/booking/verification-fields.mjs';
import {createBookingBrowser,createUseBooking} from '../../appointment-system/browser/booking/index.mjs';
import {productState} from '../../appointment-system/browser/product-state.mjs';
import '../../appointment-system/browser/booking/booking-details-fields.css';
import '../../appointment-system/browser/booking/date-time-fields.css';
import '../../appointment-system/browser/booking/receipt-fields.css';
import site from '../../appointment-settings/proof-site.json';

export const bookingBrowser=createBookingBrowser(site.booking_profile,{product:productState});
export const useBooking=createUseBooking(React,bookingBrowser);
export const {DateField,TimeField:BirthTimeField}=createDateTimeFields(React,{DatePicker,TimeField,DateInput,DateSegment,
 Label,Group,Button,Popover,Dialog,Calendar,CalendarGrid,CalendarCell,Heading,Text,FieldError,I18nProvider,parseDate,parseTime,Time});
export const VerificationFields=createVerificationFields(React);
let dependencies;
async function loadPDF(){
 if(!dependencies)dependencies=Promise.all([import('pdf-lib'),import('@pdf-lib/fontkit'),(async()=>{
  const response=await fetch(new URL('../../appointment-system/browser/booking/receipt-assets/source-sans-3-regular.ttf',import.meta.url),
   {redirect:'error',signal:AbortSignal.timeout(10000)});
  if(!response.ok)throw Error('pdf_unavailable');const buffer=await response.arrayBuffer();
  if(!buffer.byteLength || buffer.byteLength>1048576)throw Error('pdf_unavailable');return new Uint8Array(buffer);
 })()]).then(([pdf,fontkit,fontBytes])=>({...pdf,fontkit:fontkit.default,fontBytes})).catch(error=>{dependencies=null;throw error;});
 return dependencies;
}
export const ReceiptFields=createReceiptFields(React,{browser:bookingBrowser,brand:site.brand,loadPDF,theme:'proof-receipt'});
export const ReceiptFacts=createReceiptFacts(React);
export const BookingDetailsFields=createBookingDetailsFields(React,{browser:bookingBrowser,brand:site.brand,loadPDF,theme:'proof-receipt'});
