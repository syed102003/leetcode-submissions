class Solution {
    public int differenceOfSum(int[] nums) {
        int es = 0;
        int ds = 0;
        for(int i=0;i<nums.length;i++){
            int num =nums[i];
            es += num;
            while(num>0){
                ds+=num%10;
                num/=10;
            }
        }
        return Math.abs(es-ds);
    }
}
