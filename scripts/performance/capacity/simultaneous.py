"""All accounts start every measured round together. Use only on a fresh matrix database."""
import time

from operations import EXT, raw, wait
from peer_operations import ROLES, configure, prepare, verify
from probe import request_observer
from run_users import Participant, Scenario, Stopped, TARGETS
from truth import check


EXPANDED = {512: 150, 1024: 1100}


class Activity:
    """Count completely sent requests still awaiting a response or its body."""

    def __init__(self, scenario, index, role):
        self.scenario, self.index, self.role = scenario, index, role

    def check_stop(self):
        if self.scenario.stop.is_set():
            raise Stopped()

    def sent(self):
        s = self.scenario
        with s.lock:
            s.outstanding += 1
            s.peak_outstanding = max(s.peak_outstanding, s.outstanding)
            s.requests += 1
            s.senders.add(self.index)
            s.run.log("request_sent", participant=self.index, role=self.role, outstanding=s.outstanding)

    def closed(self, elapsed):
        s = self.scenario
        with s.lock:
            s.outstanding -= 1
            s.run.log("request_closed", participant=self.index, role=self.role,
                      outstanding=s.outstanding, elapsed_s=round(elapsed, 6))


def read_and_download(user, scenario):
    user.mixed(scenario)
    user.submit(scenario)
    wait(user.client, "/api/tasks/" + user.job)
    user.download(scenario)


def rotation():
    return tuple(read_and_download if role is Participant.mixed else role for role in ROLES)


def check_access(user, scenario):
    verify(user, scenario)
    other = scenario.users[(user.index + 1) % len(scenario.users)]
    raw(user.client, other.route + "/reading-position", "PUT", status=404,
        data=dict(message_id=other.ids[0], block_index=0, scroll_offset=1, anchor_data={}))


def logout_and_replay(user):
    previous = user.client.session
    check(bool(previous), "simultaneous.no_session")
    raw(user.client, "/api/auth/logout", "POST", status=204)
    # Explicitly replay the pre-logout cookie, including if the server cleared it.
    user.client.session = previous
    check(user.client.get("/api/auth/session")["authenticated"] is False, "simultaneous.logout")
    user.client.session = previous
    raw(user.client, user.route, status=401)
    user.client.session = None


def reopen(user, scenario):
    logout_and_replay(user)
    user.admission(scenario)
    check_access(user, scenario)
    raw(user.device, EXT + "/device", "DELETE", headers=user.headers, status=204)
    raw(user.device, EXT + "/catalog", headers=user.headers, status=401)
    logout_and_replay(user)


def _stage(run, users, result, name, select, *, ramp=False):
    scenario = Scenario(run, name, users)
    scenario.requests = scenario.outstanding = scenario.peak_outstanding = 0
    scenario.senders = set()

    def perform(user, s):
        action = select(user)
        role = user.failed_operation = action.__name__
        token = request_observer.set(Activity(s, user.index, role))
        started = time.monotonic()
        try:
            action(user, s)
            s.observe(role, user.index, time.monotonic() - started)
        finally:
            request_observer.reset(token)

    with run.stage(name):
        summary = scenario.execute(perform, ramp=ramp)
        # Scenario.call tracks only browser calls. Count extension and helper
        # traffic at the transport instead, and keep every interrupted actor.
        del summary["peak_inflight"]
        summary.update(peak_outstanding=scenario.peak_outstanding, sent_requests=scenario.requests,
                       sending_users=len(scenario.senders), pending=scenario.outstanding)
        result["scenarios"][name] = summary
        run.log("scenario", **summary)
        if scenario.fatal:
            raise scenario.fatal
        check(not summary["first_error"] and summary["outcomes"] == {"completed": len(users)},
              "simultaneous.incomplete")
        check(scenario.outstanding == 0 and scenario.senders == {u.index for u in users},
              "simultaneous.dispatch")
        return summary


def exercise(admin, result, *, expanded=False):
    run = admin.run
    targets = EXPANDED if expanded else TARGETS
    check(run.tier in targets, "simultaneous.tier")
    target = targets[run.tier]
    roles = rotation()
    check(target >= len(roles) and target % len(roles) == 0, "simultaneous.size")
    users = [Participant(run, index) for index in range(target)]
    result.update(profile="expanded" if expanded else "simultaneous",
                  target_users=target, completed_rounds=0, scenarios={},
                  rotation=[role.__name__ for role in roles])
    configure(admin)
    _stage(run, users, result, "setup", lambda _: prepare, ramp=True)
    for field in ("owner", "cid", "project"):
        check(len({getattr(u, field) for u in users}) == target, "simultaneous.duplicate")
    check(len({u.client.session for u in users}) == target, "simultaneous.session")
    for i in range(len(roles)):
        summary = _stage(run, users, result, f"round_{i}", lambda u: roles[(u.index + i) % len(roles)])
        for role in roles:
            check(summary["timings"][role.__name__]["n"] == target // len(roles), "simultaneous.role")
        result["completed_rounds"] += 1
        admin.sample_database()
    _stage(run, users, result, "verify", lambda _: check_access)
    _stage(run, users, result, "reopen", lambda _: reopen)
    return users


def expand(admin, result):
    exercise(admin, result, expanded=True)


def continuous(run, users, result):
    # Additional measurements only. The original five rounds, all verification,
    # sign-out, drain and full Web return must have completed first.
    from copy import copy
    from operations import CLIENT, CONVERSATIONS, create, fields, pair, uid, window
    from peer_operations import PAYLOAD, expected_bytes
    from queue_snapshot import drain
    check(result['completed_rounds'] == 5 and result['target_users'] == len(users), 'continued.precondition')
    roles=rotation()
    loops={256:6,512:2}[run.tier]
    extra=result['continued']=dict(scenarios={}, accounts=len(users), loops=loops)
    def restart(u,s):
        u.admission(s)
        u.history=[copy(u)]
        u.device,u.headers,u.project=pair(u.client,u.owner,continuous=True)
    def refresh(u):
        if time.monotonic() < u.device.refresh_at: return
        header={'Origin':u.headers['Origin']}
        grant=u.device.get(EXT+'/token','POST',headers=header,data=dict(client=CLIENT,refresh=u.device.refresh_live))
        check(not u.device.session and grant['user_id']==u.owner,'continued.identity')
        u.device.refresh_live=grant['refresh_token']
        u.device.refresh_at=time.monotonic()+420
        u.headers['Authorization']='Bearer '+grant['access_token']
    def nonstop(u,s):
        for cycle in range(loops):
            u.failed_operation='new_private_content'
            u.marker=f'continuation{u.index:06d}run{cycle:04d}'
            u.bodies=[u.marker+' question',u.marker+' answer']
            u.original=u.bodies.copy()
            u.suffix=[u.marker+' more',u.marker+' done']
            u.cid=create(u.client,'Synthetic',u.original)
            u.route=CONVERSATIONS+'/'+u.cid
            u.ids=[str(uid(m['id'])) for m in window(u.client,u.cid,u.original)]
            u.source=create(u.client,'Source',u.suffix)
            u.target=create(u.client,'Target',u.original)
            for i in range(len(roles)):
                action=roles[(u.index+i+cycle)%len(roles)]
                u.failed_operation=action.__name__
                stamp=time.monotonic()
                token=request_observer.set(Activity(s,u.index,u.failed_operation))
                try:
                    refresh(u)
                    action(u,s)
                    s.observe(action.__name__,u.index,time.monotonic()-stamp)
                finally:
                    request_observer.reset(token)
            u.history.append(copy(u))
            s.run.log('cycle_complete',participant=u.index,cycle=cycle)
    def recheck(u,s):
        u.session(s)
        expected={};total=0
        for h in u.history:
            expected.update({h.cid:h.bodies,h.source:h.suffix,h.target:h.original+h.suffix,h.imported:h.import_text,h.captured:h.plugin_text})
            total+=expected_bytes(h)
            check(raw(u.client,f'/api/attachments/{h.asset}/content')==PAYLOAD,'continued.asset')
            for cid in (h.captured,h.imported):
                fields(u.client.get(f'{CONVERSATIONS}/{cid}'),dict(project_id=h.project),'continued.project')
        check(len(expected)==5*(loops+1) and {r['id']for r in u.client.get(CONVERSATIONS)}==set(expected),'continued.library')
        for cid,texts in expected.items(): window(u.client,cid,texts)
        other=s.users[(u.index+1)%len(users)]
        raw(u.client,other.route,status=404)
        raw(u.client,other.route+'/reading-position','PUT',status=404,data=dict(message_id=other.ids[0],block_index=0,scroll_offset=1,anchor_data={}))
        for actor in other.history:
            raw(u.client,f'/api/attachments/{actor.asset}/content',status=404)
            raw(u.client,actor.append_url,status=404)
        refresh(u)
        raw(u.device,other.plugin_url,headers=u.headers,status=404)
        usage=u.client.get('/api/me/storage')
        fields(usage['breakdown'],dict(messages=total,attachments=len(PAYLOAD)),'continued.breakdown')
        check(usage['used_bytes']==total+len(PAYLOAD),'continued.total')
        raw(u.device,EXT+'/device','DELETE',headers=u.headers,status=204)
        raw(u.device,EXT+'/catalog',headers=u.headers,status=401)
        logout_and_replay(u)
    _stage(run,users,extra,'reauthorize',lambda _:restart)
    row=_stage(run,users,extra,'continuous',lambda _:nonstop)
    for role in roles: check(row['timings'][role.__name__]['n']==loops*len(users),'continued.roles')
    _stage(run,users,extra,'recheck',lambda _:recheck)
    expected=dict(target_users=(loops+1)*len(users))
    with run.stage('continued_drain'):
        drain(run,expected)
    extra['expected_tasks_per_kind']=expected['target_users']
    extra['queue_drain']=expected['queue_drain']
