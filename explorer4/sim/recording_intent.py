"""Explicit simulation actor/class labels, never inferred human demonstrations."""
ACTORS={'unknown','human_operator','codex_agent'}
CLASSES={'TECHNICAL','HUMAN_DEMONSTRATION','SCRIPTED_EXPERT'}


def intent(payload,controller='manual'):
    trigger=payload.get('actor','unknown')
    category=payload.get('capture_class','SCRIPTED_EXPERT' if controller=='scripted_expert' else 'TECHNICAL')
    if trigger not in ACTORS or category not in CLASSES:
        raise ValueError('Unknown simulation recording actor or capture class')
    if category=='HUMAN_DEMONSTRATION' and (trigger!='human_operator' or controller!='manual'):
        raise ValueError('A human demonstration requires its explicit human actor and manual input')
    if category=='SCRIPTED_EXPERT' and controller!='scripted_expert':
        raise ValueError('Scripted expert provenance requires the actual native teacher')
    scripted=controller=='scripted_expert'
    actor='scripted_controller' if scripted else trigger
    source='scripted_expert' if scripted else {'human_operator':'human','codex_agent':'technical_agent','unknown':'unknown'}[trigger]
    return {'recording_actor':actor,'recording_trigger_actor':trigger,'capture_class':category,
            'command_source':source,'actor_provenance':'native_teacher' if scripted else 'explicit_caller_declaration',
            'training_eligible':False,'review_required':True,'task_outcome':'unknown',
            'episode_purpose':'technical_simulation_check' if category=='TECHNICAL' else 'unreviewed_simulation_recording'}


def validate(value):
    if 'capture_class' not in value:return
    result=intent({'actor':value.get('recording_trigger_actor'), 'capture_class':value['capture_class']},
                  'scripted_expert' if value.get('recording_actor')=='scripted_controller' else 'manual')
    for name in ('recording_actor','command_source','capture_class','training_eligible'):
        if value.get(name)!=result[name]:raise ValueError('Simulation actor/class provenance mismatch: '+name)
