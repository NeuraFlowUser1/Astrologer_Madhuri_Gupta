/** The proof website's "find your appointment" page: the package's lookup by the name and phone number given when
 * booking (browser/booking/booking-details*.mjs), its facts, its refresh and its PDF. */
import * as React from 'react';
import {BookingDetailsFields} from './ui-adapter.mjs';

const h=React.createElement;
export default function DetailsPage({words}){
 return h('section',{className:'proof-booking proof-details-page'},h('h1',null,words.booking.detailsTitle2),h(BookingDetailsFields,{}));
}
