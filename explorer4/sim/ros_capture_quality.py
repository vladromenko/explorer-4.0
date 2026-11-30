"""Continuity review preserves native SIM zero/paused time instead of wall-time guesses."""
from explorer4.fleet_capture_quality import Quality


class SimQuality(Quality):
    def summary(self):
        value=super().summary()
        value['issues']=[row for row in value['issues'] if row['code']!='source_clock_unavailable']
        for topic,row in value['streams'].items():
            if min(row['first_source_ns'],row['last_source_ns'])<0:value['issues'].append({'code':'source_clock_unavailable','topic':topic})
        value.update(domain='SIM',source_clock='native simulation nanoseconds; zero is valid',
            paused_clock_semantics='Repeated source timestamps remain review items; correlate them with the recorded /clock stream',
            scope='Saved SIM diagnostics, receive-time continuity and native source stamps; no physical synchronization claim')
        value['status']='needs_review' if value['issues'] else 'accepted_technical'
        return value
