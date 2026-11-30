def missing_policy_request(client, json):
    """Exercise preview then apply for existing successful-policy scenarios."""
    payload=dict(json)
    if payload.get('action')=='apply':
        preview=client.post('/api/missing-policy',json={**payload,'action':'preview'})
        if preview.status_code!=200:return preview
        payload['preview_token']=preview.get_json()['preview_token']
    return client.post('/api/missing-policy',json=payload)
