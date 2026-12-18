"""The host's Razorpay accounts: version 1 records and each provider's own records; no requests.

Creation always uses the exact pinned version (`pinned`, and `create_order` refuses any adapter
without create authority). Reads for a saved booking go through `reading`: for a provider's merchant
that is her merchant's current key, also after the booking's own key was replaced; version 1 records
keep their pinned key exactly as before. No key or secret is ever part of a repr or an answer.
"""
from .connection import StorageUnavailable
from .razorpay import Credentials,Razorpay,RazorpayFailure,merchant_identity

STATES=('active','retired')


class Accounts:
    def __init__(self,adapters,*,current_versions,providers=None,states=None):
        self._adapters={}
        for adapter in adapters:
            c=adapter.credentials
            key=(merchant_identity(c.merchant_id),c.mode,c.version)
            if key in self._adapters:
                raise ValueError('Duplicate payment credential identity.')
            self._adapters[key]=adapter
        self._current=dict(current_versions)
        # merchant -> provider id, only for each provider's own records (version 1 has none).
        self._providers={merchant_identity(m):p for m,p in dict(providers or {}).items()}
        if any(m is None or type(p) is not str for m,p in self._providers.items()):
            raise ValueError('Invalid payment account owner.')
        # A provider record's state is her host value's; a version 1 record's follows create authority.
        declared=dict(states or {})
        self._states={key:declared.get(key) or ('active' if a.creation_allowed else 'retired')
                      for key,a in self._adapters.items()}
        if any(value not in STATES for value in self._states.values()):
            raise ValueError('Invalid payment account state.')
        # One reading record per provider merchant and mode: the parser allows one record each.
        self._readers={}
        for (merchant,mode,version),adapter in self._adapters.items():
            if merchant in self._providers:
                if (merchant,mode) in self._readers:
                    raise ValueError('A provider merchant has one record per mode.')
                self._readers[(merchant,mode)]=adapter

    def __repr__(self):
        return 'Accounts(%d records)'%len(self._adapters)

    def pinned(self,merchant,mode,version):
        adapter=self._adapters.get((merchant_identity(merchant),mode,version))
        if adapter is None:
            raise RazorpayFailure('payment_configuration_missing')
        return adapter

    def current(self,merchant,mode):
        identity=merchant_identity(merchant)
        return self.pinned(identity,mode,self._current.get((identity,mode)))

    def reading(self,merchant,mode,version):
        """The adapter for every GET on a saved booking (and, with version None, on a verified event).

        A provider's merchant reads through her one record of that merchant and mode (active, else
        retired). For a booking pinned to another version (a replaced key, listed or not), the answer
        reports the booking's own (merchant, mode, version), so `matches_intent` holds, while every
        GET goes through that record (`read_adapter`); it can never create an order. Version 1
        records keep their pinned key (version None: the version 1 current key).
        """
        identity=merchant_identity(merchant)
        reader=self._readers.get((identity,mode))
        if reader is None:
            return self.current(identity,mode) if version is None else self.pinned(identity,mode,version)
        if version is None or version==reader.credentials.version:
            return reader
        try:
            view=Razorpay(Credentials(identity,mode,version,reader.credentials.key_id,reader.credentials.key_secret),
                          transport=reader.transport)
        except RazorpayFailure:
            raise RazorpayFailure('payment_configuration_missing') from None
        view.creation_allowed=False
        view.read_adapter=reader
        return view

    def provider_of(self,merchant):
        return self._providers.get(merchant_identity(merchant))

    def records(self):
        """(provider_id or None, merchant, mode, version, state) for every record; never a key."""
        return tuple(sorted(((self._providers.get(m),m,mode,v,self._states[(m,mode,v)])
                             for (m,mode,v) in self._adapters),key=lambda r:(r[0] or '',r[1],r[2],r[3])))

    def adapters(self):
        return tuple(self._adapters.values())


def requesting_credentials(adapter):
    """The credentials whose key actually made an adapter's GET requests."""
    while getattr(adapter,'read_adapter',None) is not None:
        adapter=adapter.read_adapter
    return adapter.credentials


def note_refused(store,accounts,adapter):
    """Refusal hooks (C8): mark her account once, after the request's own outcome is saved.

    Only for a provider's own record (version 1 records are never marked); the mark names the key that
    was refused. A failed mark never changes the visitor's or the job's answer.
    """
    if accounts is None or adapter is None:
        return False
    credentials=requesting_credentials(adapter)
    provider=accounts.provider_of(credentials.merchant_id)
    if provider is None:
        return False
    try:
        return store.note_provider_payment_problem(provider,merchant_identity(credentials.merchant_id),
            credentials.mode,credentials.version,'credentials_refused') is True
    except StorageUnavailable:
        return False
