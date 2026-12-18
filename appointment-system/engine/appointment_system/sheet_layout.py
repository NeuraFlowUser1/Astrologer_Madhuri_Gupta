"""Explicit tabs for new workbooks; retained layouts keep their exact names."""
import re
from urllib.parse import quote
from .google_workspace import (DRIVE, FILE_FIELDS, SHEETS, WorkspaceFailure,
    resource_id, row_matches, column_name)

# A format 3 booking's 'Appointments' row ends with its own 8-digit number (session 3.4, plan 4.16):
# 22 cells, the number at index 21, which approve_sheet_projection (052) checks is the booking's own.
# A booking made under versions 1 and 2 keeps its 21 cells (RD-69). The history tab keeps its layout.
BOOKING_NUMBER_HEADER = 'Booking number'
BOOKING_NUMBER = re.compile(r'[1-9][0-9]{7}\Z')
APPOINTMENTS, APPOINTMENTS_ID = 'Appointments', 4010


def appointment_headers():
    """The 'Appointments' tab's headers, the booking number last. Every installation 2.0 serves is format 3 (chunk 03,
    plan 8.1: the host refuses a version 1 or 2 document), so there is no other form."""
    from .sheet_projection import BOOKING_HEADERS
    return BOOKING_HEADERS + [BOOKING_NUMBER_HEADER]


def booking_number_cell(snapshot):
    """The last cell of a format 3 booking's row: its number as the database keeps it, never made up."""
    number = snapshot.get('booking_number') if type(snapshot) is dict else None
    if type(number) is not str or not BOOKING_NUMBER.fullmatch(number):
        raise WorkspaceFailure('google_row_invalid')
    return number


def widened(workspace, identifier, tab):
    """RD-69 (chunk 03): a 1.x website's 'Appointments' tab was made 21 columns wide for its 21 headers (1.x
    `sheet_layout.py`, `columnCount: len(headers)`), and 2.0 writes 22. The first time the worker prepares that tab
    after the move, one column is appended to it, once, and read back; the caller then writes the 22nd header
    (`unfinished_header`). No row is touched: old bookings keep their 21 cells and new ones write 22. A tab of any
    other width, or whose header row is not exactly the 1.x headers, is answered unchanged, for the caller's own
    checks to refuse. Answers the tab's properties as Google holds them afterwards."""
    from .sheet_projection import BOOKING_HEADERS
    if ((tab.get('sheetId'),tab.get('title'))!=(APPOINTMENTS_ID,APPOINTMENTS) or not adequate_grid(tab,len(BOOKING_HEADERS))
            or tab['gridProperties']['columnCount']!=len(BOOKING_HEADERS)):
        return tab
    url=SHEETS+identifier+'/values/'+quote(f"'{APPOINTMENTS}'!A1:{column_name(len(BOOKING_HEADERS))}1",safe='')
    _,existing=workspace.request('GET',url)
    if existing.get('values')!=[BOOKING_HEADERS]:
        return tab
    workspace.request('POST',SHEETS+identifier+':batchUpdate',body={'requests':[{'appendDimension':{
        'sheetId':APPOINTMENTS_ID,'dimension':'COLUMNS','length':1}}]})
    _,data=workspace.request('GET',SHEETS+identifier,params={'fields':'sheets(properties)'})
    try:
        found=[s['properties'] for s in data['sheets'] if s['properties'].get('sheetId')==APPOINTMENTS_ID]
        if len(found)!=1 or found[0].get('title')!=APPOINTMENTS or not adequate_grid(found[0],len(BOOKING_HEADERS)+1):
            raise ValueError()
    except (KeyError,TypeError,ValueError,AttributeError):
        raise WorkspaceFailure('google_sheet_readback_unresolved',uncertain=True) from None
    return found[0]


def unfinished_header(tab, values, headers):
    """The 1.x headers alone on the 22-column 'Appointments' tab (just widened, or widened before a stop): its last
    header, the booking number, is still to be written (RD-69). `tab` is the tab's properties, None for a tab just
    added."""
    return (type(tab) is dict and (tab.get('sheetId'),tab.get('title'))==(APPOINTMENTS_ID,APPOINTMENTS)
            and headers==appointment_headers() and adequate_grid(tab,len(headers))
            and tab['gridProperties']['columnCount']==len(headers) and values==[headers[:-1]])


def adequate_grid(tab,columns):
    grid=tab.get('gridProperties')
    return (type(grid) is dict and type(grid.get('rowCount')) is int
            and type(grid.get('columnCount')) is int
            and grid['rowCount']>=10000 and grid['columnCount']>=columns)


def prepare_named_tab(workspace, identifier, intent, title, tab_id, headers):
    identifier=resource_id(identifier)
    _,file=workspace.request('GET',DRIVE+'/'+identifier,params={'fields':FILE_FIELDS})
    if workspace.validate_workbook(file,intent)!=identifier:
        raise WorkspaceFailure('google_workbook_owner_mismatch')
    _,data=workspace.request('GET',SHEETS+identifier,params={'fields':'sheets(properties)'})
    try:
        tabs=[s['properties'] for s in data['sheets']]
        matching=[t for t in tabs if t.get('sheetId')==tab_id or t.get('title')==title]
    except (KeyError,TypeError,AttributeError):
        raise WorkspaceFailure('google_workbook_layout_changed') from None
    if (tab_id,title)==(APPOINTMENTS_ID,APPOINTMENTS) and len(matching)==1:
        matching=[widened(workspace,identifier,matching[0])]
    try:
        if not matching:
            workspace.request('POST',SHEETS+identifier+':batchUpdate',body={'requests':[{'addSheet':{'properties':{
                'sheetId':tab_id,'title':title,'gridProperties':{'rowCount':10000,'columnCount':len(headers),'frozenRowCount':1}}}}]})
        elif (len(matching)!=1 or matching[0].get('sheetId')!=tab_id or matching[0].get('title')!=title
              or not adequate_grid(matching[0],len(headers))):
            raise ValueError()
    except (KeyError,ValueError,TypeError,AttributeError):
        raise WorkspaceFailure('google_workbook_layout_changed') from None
    url=SHEETS+identifier+'/values/'+quote(f"'{title}'!A1:{column_name(len(headers))}1",safe='')
    _,existing=workspace.request('GET',url)
    values=existing.get('values',[])
    if unfinished_header(matching[0] if matching else None,values,headers) or not row_matches(values,headers):
        workspace.request('PUT',url,params={'valueInputOption':'RAW'},body={'values':[headers]})
        _,observed=workspace.request('GET',url)
        if not row_matches(observed.get('values',[]),headers):
            raise WorkspaceFailure('google_sheet_readback_unresolved',uncertain=True)
    return title


def prepare_standard_workbook(workspace, identifier, intent):
    from .sheet_projection import ENQUIRY_HEADERS
    from .google_workspace import HISTORY_HEADERS as BOOKING_HISTORY
    from .contact_records import HISTORY_HEADERS as ENQUIRY_HISTORY
    definitions=[('Appointments',4010,appointment_headers()),('Enquiries',4011,ENQUIRY_HEADERS),
        ('Appointment history',4004,BOOKING_HISTORY),('Enquiry history',4005,ENQUIRY_HISTORY)]
    identifier=resource_id(identifier)
    _,file=workspace.request('GET',DRIVE+'/'+identifier,params={'fields':FILE_FIELDS})
    if workspace.validate_workbook(file,intent)!=identifier:
        raise WorkspaceFailure('google_workbook_owner_mismatch')
    _,data=workspace.request('GET',SHEETS+identifier,params={'fields':'sheets(properties)'})
    missing=[];found={}
    try:
        tabs=[s['properties'] for s in data['sheets']]
        for title,tab,headers in definitions:
            matches=[t for t in tabs if t.get('sheetId')==tab or t.get('title')==title]
            if (tab,title)==(APPOINTMENTS_ID,APPOINTMENTS) and len(matches)==1:
                matches=[widened(workspace,identifier,matches[0])]
            found[title]=matches[0] if len(matches)==1 else None
            if not matches:
                missing.append({'addSheet':{'properties':{'sheetId':tab,'title':title,
                    'gridProperties':{'rowCount':10000,'columnCount':len(headers),'frozenRowCount':1}}}})
            elif (len(matches)!=1 or matches[0].get('sheetId')!=tab or matches[0].get('title')!=title
                or not adequate_grid(matches[0],len(headers))):
                raise ValueError()
    except (KeyError,ValueError,TypeError,AttributeError):
        raise WorkspaceFailure('google_workbook_layout_changed') from None
    if missing:
        workspace.request('POST',SHEETS+identifier+':batchUpdate',body={'requests':missing})
    ranges=[f"'{title}'!A1:{column_name(len(headers))}1" for title,_,headers in definitions]
    def read_headers():
        _,result=workspace.request('GET',SHEETS+identifier+'/values:batchGet',params={'ranges':ranges})
        try:
            rows=result['valueRanges']
            if len(rows)!=len(definitions):raise ValueError()
            for row,address,(title,_,headers) in zip(rows,ranges,definitions):
                if row.get('range') not in (address,address.replace("'",'')):raise ValueError()
                if not unfinished_header(found[title],row.get('values'),headers):
                    row_matches(row.get('values',[]),headers)
        except (KeyError,ValueError,TypeError,AttributeError,WorkspaceFailure):
            raise WorkspaceFailure('google_workbook_layout_changed') from None
        return rows
    def unwritten(rows):
        return [{'range':address,'values':[headers]} for row,address,(title,_,headers) in zip(rows,ranges,definitions)
                if not row.get('values') or unfinished_header(found[title],row.get('values'),headers)]
    writes=unwritten(read_headers())
    if writes:
        workspace.request('POST',SHEETS+identifier+'/values:batchUpdate',body={'valueInputOption':'RAW','data':writes})
        if unwritten(read_headers()):
            raise WorkspaceFailure('google_sheet_readback_unresolved',uncertain=True)
