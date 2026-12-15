import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import pandas as pd
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from data_contract import validate_training_data

class ContractTest(unittest.TestCase):
    def base(self):
        records=[]
        for y,m in [(2026,5),(2026,6),(2026,7)]:
            records.append(dict(ItemCode=600308,Year=y,MonthNo=m,Secondary_Sales_Qty=5,
                         Primary_Sales_Qty=3,Free_Qty=0,Available_Primary_Inventory_Qty=50,
                         Distributor_Inventory_Qty=50,Blocked_Stock_Qty=0,Inspection_Stock_Qty=0,
                         Total_Primary_Inventory_Qty=50,Bonus_Flag=0,Supply_Constraint_Flag=0,
                         Distributor_Buffer_Flag=0,Target_Source_Col='Net_Sales_Qty'))
        return pd.DataFrame(records)
    def check(self,frame,cutoff=202607):
        with TemporaryDirectory() as tmp:
            dp,fp=Path(tmp)/'data.xlsx',Path(tmp)/'focus.xlsx'
            dp.write_bytes(b'mocked');fp.write_bytes(b'mocked')
            with patch('data_contract.pd.read_excel',side_effect=[frame,pd.DataFrame({'Code':[600308]})]):
                return validate_training_data(dp,fp,min_records=1,cutoff=cutoff)
    def test_frozen_july_accepted(self):
        r=self.check(self.base());self.assertEqual(r['last_month'],'2026-07')
    def test_no_august_leakage(self):
        frame=self.base();frame.loc[len(frame)]=frame.iloc[-1].to_dict()
        frame.loc[len(frame)-1,'MonthNo']=8
        with self.assertRaisesRegex(ValueError,'LEAKAGE'):self.check(frame)
    def test_duplicate_rejected(self):
        frame=pd.concat([self.base(),self.base().tail(1)],ignore_index=True)
        with self.assertRaisesRegex(ValueError,'Duplicate'):self.check(frame)
    def test_gap_rejected(self):
        frame=self.base().query('MonthNo != 6').copy()
        with self.assertRaisesRegex(ValueError,'Missing global history'):self.check(frame)

    def test_unstamped_raw_extract_rejected(self):
        frame=self.base().drop(columns=['Target_Source_Col'])
        with self.assertRaisesRegex(ValueError,'Not a prepared file'):self.check(frame)
    def test_wrong_target_rejected(self):
        frame=self.base();frame['Target_Source_Col']='Invoice_Qty'
        with self.assertRaisesRegex(ValueError,'!= expected'):self.check(frame)
    def test_october_cutoff_accepted(self):
        frame=self.base()
        for m in (8,9,10):
            r=frame.iloc[-1].to_dict();r['MonthNo']=m;frame.loc[len(frame)]=r
        self.assertEqual(self.check(frame,cutoff=202610)['last_month'],'2026-10')

if __name__=='__main__':unittest.main()
