#!/usr/bin/env python3
"""Owner grant -> paired command -> revocation on ephemeral entries only."""
from test_credentials import NS, Mock, patch, si, add, fake, HttpError, contextlib, unittest, TestCase
class OwnerPath(TestCase):
    def test_round_trip(self):
        for service,key,var in [('github',fake('github_pat_'),'GH_TOKEN'),('cloudflare',fake('cfut_'),'CLOUDFLARE_API_TOKEN'),('cloudflare',fake('cfat_'),'CLOUDFLARE_API_TOKEN')]:
            state={'items':{},'secrets':{},'devices':{'d':{'label':'Mac'},'a':{'label':'AI 接入 测试'}}}
            row=add(state,service,key,account='a'*32 if key.startswith('cfat_') else '')
            path='/v2/items/'+row['id']+'/update'
            srv=NS(store=NS(locked=contextlib.nullcontext,load=lambda fd:(1,state),save=Mock()),ai_uses=Mock(),journal=NS(folder=None))
            def ask(device,**body):
                return si.handle(srv,path,device,body)
            with patch.object(si,'require_device',side_effect=lambda s,d,p:d),patch.object(si,'owner',side_effect=lambda s,t,d:d=='d'),patch.object(si,'paired',return_value=True) as paired,patch.object(si,'recorded',return_value=contextlib.nullcontext()),patch('usage_log.usage') as usage:
                for body in [dict(allow_ai=True),dict(mcp_take='test')]:
                    with self.assertRaises(HttpError) as e:ask('a',**body)
                    self.assertEqual(e.exception.status,403)
                self.assertTrue(ask('d',allow_ai=True)['ai_allowed'])
                paired.return_value=False
                with self.assertRaises(HttpError) as e:ask('a',mcp_take='test')
                self.assertEqual(e.exception.status,401)
                paired.return_value=True
                self.assertEqual(ask('a',mcp_take='test')['env'][var],key)
                usage.assert_called_once()
                self.assertNotIn(key,str(usage.call_args))
                usage.side_effect=OSError('fixture')
                with self.assertRaises(HttpError) as e:ask('a',mcp_take='test')
                self.assertEqual(e.exception.status,503)
                self.assertFalse(ask('d',allow_ai=False)['ai_allowed'])
                with self.assertRaises(HttpError) as e:ask('a',mcp_take='test')
                self.assertEqual(e.exception.status,403)
                self.assertEqual(srv.store.save.call_count,2)
if __name__=='__main__':
    unittest.main(defaultTest='OwnerPath',verbosity=2)
