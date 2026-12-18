/** The proof website's saved-booking page: the booking this browser keeps (read through the package's controller and
 * receipt fields), or, when it keeps none, the package's lookup by name and phone number. Opening it with nothing saved
 * reads nothing. */
import * as React from 'react';
import {bookingBrowser,useBooking,ReceiptFields,BookingDetailsFields} from './ui-adapter.mjs';

const h=React.createElement;
const saved=()=>{try{return !!bookingBrowser.receipts.readReceipt(window.sessionStorage);}catch{return true;}};

function SavedBooking({words}){
 const flow=useBooking(),{state}=flow;
 return h(React.Fragment,null,state.error?h('p',{role:'alert',className:'proof-alert'},state.error):null,h(ReceiptFields,{flow}),
  h('p',null,h('button',{type:'button',disabled:state.busy || !flow.available,onClick:()=>void flow.check()},words.refresh)));
}

export default function ReceiptPage({words:all}){
 const [kept]=React.useState(saved);
 return h('section',{className:'proof-booking proof-receipt-page'},h('h1',null,all.booking.receiptTitle),
  kept?h(SavedBooking,{words:all.booking}):h(BookingDetailsFields,{}));
}
